"""The Pipecat voice engine's endpoints (ADR 0038). Two ways to serve them, the same paths either way:
- inside the brain (default): app/main.py includes this router under /api;
- on its own, as a second container in the brain's pod (`python -m pipecat_agent`, standalone.py, port 8100), with
  PIPECAT_IN_BRAIN=false on the brain and the load balancer sending /api/v1/pipecat/* to port 8100.


    GET   /api/v1/pipecat/health           liveness, live calls, the modes in use
    POST  /api/v1/pipecat/offer            a browser call: WebRTC offer (SDP) + call details -> answer. Starts the call.
    PATCH /api/v1/pipecat/offer            late ICE candidates (trickle), if the browser sends them
    POST  /api/v1/pipecat/livekit/webhook  a phone call from the media gateway (gateway/, phone.py); on when LIVEKIT_URL is set

Either way the engine reaches the brain's conversation only through the brain link (WS /api/v1/voice/link, on
loopback): nothing here imports the brain's code.

The browser talks to this service over WebRTC (SmallWebRTCTransport: audio both ways plus a data channel for
events, keypad codes and typed text). WebRTC gives the browser's own echo cancellation, noise suppression and
gain control on the microphone, and jitter handling both ways. Each call opens its own link to the brain first,
so a brain that is down or busy is refused before any audio flows.

Phone calls: Cisco CUBE -> the media gateway (LiveKit SIP) -> a LiveKit room per call -> this service joins it with
LiveKitTransport and runs the same pipeline (phone.py, ADR 0037). Browser and phone calls share the line limit.
"""

import asyncio
import time

from fastapi import APIRouter, HTTPException, Request
from loguru import logger
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.request_handler import (
    SmallWebRTCPatchRequest,
    SmallWebRTCRequest,
    SmallWebRTCRequestHandler,
)
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.workers.runner import WorkerRunner

from pipecat_agent import logs, phone
from pipecat_agent.brain_link import BrainLink, BrainUnavailable
from pipecat_agent.config import get_settings, load
from pipecat_agent.mixer import CallMixer
from pipecat_agent.pipeline import build, call_models, make_filter

settings = get_settings()
logs.setup(settings.log_level)  # Pipecat logs through loguru; the brain's own logs are unchanged
# The office proxy's certificates (USE_SYSTEM_CERTS): the brain injects truststore at start, before any call opens a
# Sarvam or Groq socket. CORS for the test UI: the brain's own middleware (CORS_ORIGINS) covers these routes too.
router = APIRouter(prefix="/v1/pipecat", tags=["pipecat"])
handler = SmallWebRTCRequestHandler()
CALLS: dict[str, dict] = {}  # pc_id -> {"task", "turn_taker", "started"}
_tasks: set[asyncio.Task] = set()

router.include_router(phone.make_router(CALLS, _tasks, settings, lambda s: _modes(s)))

CHOICES = {"turn_mode": ("smart_turn", "silence", "sarvam_vad"), "barge_in": ("classify", "pipecat"),
           "noise_filter": ("none", "rnnoise", "hush", "krisp"), "stt_provider": ("sarvam", "sarvam_http", "groq"),
           "turn_completion": ("off", "llm")}  # off: the voice test's "without the brain's check" comparison  # off: no "...and" wait of ours (the voice test's "pure Pipecat" variant)


def _modes(s) -> dict:
    return {"turn_mode": s.turn_mode, "barge_in": s.barge_in, "noise_filter": s.noise_filter, "stt": s.stt_provider,
            "tts": f"{s.tts_provider}:{s.sarvam_tts_model}", "incomplete_rule": s.incomplete_rule}


@router.get("/health")
def health():
    return {"status": "ok", "engine": "pipecat", "live_calls": len(CALLS), "max_live_calls": settings.max_live_calls,
            "modes": _modes(settings), "brain": settings.brain_url, "phone_calls": phone.enabled(settings)}


@router.post("/offer")
async def offer(request: Request):
    body = await request.json()
    if not isinstance(body, dict) or not body.get("sdp") or body.get("type") != "offer":
        raise HTTPException(400, "expected a WebRTC offer: {sdp, type: 'offer'}")
    data = body.get("request_data") or body.get("requestData") or {}
    if body.get("pc_id") and body["pc_id"] in CALLS:  # renegotiation of a live call
        answer = await handler.handle_web_request(SmallWebRTCRequest.from_dict(body), _no_new_call)
        return answer
    if settings.max_live_calls and len(CALLS) >= settings.max_live_calls:
        raise HTTPException(503, "all lines are busy")
    overrides = {k: v for k, v in (data.get("modes") or {}).items() if k in CHOICES and v in CHOICES[k]}
    s = load(**overrides)
    link = BrainLink(s.link_url)
    caller = str(data.get("caller_number") or "")[:20] or None
    setup, began = {}, time.perf_counter()  # where call set-up time goes (it delays the greeting)
    try:
        ready = await link.start(caller_number=caller, language=data.get("language") or "hi",
                                 session_id=data.get("session_id"), session_token=data.get("session_token"))
    except BrainUnavailable as e:
        raise HTTPException(503, f"the brain is not reachable or busy ({e})") from e
    setup["brain_ms"] = round((time.perf_counter() - began) * 1000)
    try:
        audio_filter = make_filter(s)
    except Exception as e:
        await link.close("setup failed")
        raise HTTPException(400, str(e)) from e

    async def start_call(connection):
        t_build = time.perf_counter()
        models = await call_models(s)  # off the event loop: live calls keep their audio while this one starts
        mixer = CallMixer(on_played=link.agent_audio, music_rate=s.audio_rate)
        transport = SmallWebRTCTransport(connection, TransportParams(
            audio_in_enabled=True, audio_out_enabled=True, audio_in_sample_rate=s.audio_rate,
            audio_out_sample_rate=s.audio_rate, audio_in_filter=audio_filter, audio_out_mixer=mixer))
        worker, turn_taker = build(transport, s, link, ready, mixer, **models)
        setup["pipeline_ms"] = round((time.perf_counter() - t_build) * 1000)  # incl. loading Smart Turn for this call
        link.on_agent_joined = turn_taker.agent_joined
        link.on_desk_audio = mixer.feed_desk
        link.on_close = turn_taker.end_call

        @transport.event_handler("on_client_connected")
        async def connected(transport, client):
            await turn_taker.tell({"type": "ready", "session_id": ready["session_id"], "engine": "pipecat",
                                   "modes": _modes(s), "sample_rate": s.audio_rate})
            await turn_taker.begin()

        @transport.event_handler("on_client_disconnected")
        async def disconnected(transport, client):
            turn_taker.end_reason = turn_taker.end_reason or "caller hung up"
            await worker.cancel(reason="client disconnected")

        async def run():
            try:
                runner = WorkerRunner(handle_sigint=False)
                await runner.add_workers(worker)
                await runner.run()
            except Exception:
                logger.exception("call pipeline failed")
            finally:
                CALLS.pop(connection.pc_id, None)
                await link.close(turn_taker.end_reason or "caller hung up")

        task = asyncio.create_task(run())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        CALLS[connection.pc_id] = {"task": task, "turn_taker": turn_taker, "started": time.time(), "modes": _modes(s)}

    t_rtc = time.perf_counter()
    try:
        answer = await handler.handle_web_request(SmallWebRTCRequest.from_dict(
            {k: body[k] for k in ("sdp", "type", "pc_id", "restart_pc") if k in body}), start_call)
    except Exception as e:
        await link.close("setup failed")
        raise HTTPException(500, f"could not start the call ({type(e).__name__})") from e
    setup["webrtc_ms"] = round((time.perf_counter() - t_rtc) * 1000) - setup.get("pipeline_ms", 0)
    setup["total_ms"] = round((time.perf_counter() - began) * 1000)
    logger.info(f"call set up: {setup}")  # brain = the brain link opening the call; webrtc = the answer (ICE gathering)
    return {**answer, "session_id": ready["session_id"], "modes": _modes(s)}


async def _no_new_call(connection):
    return None


@router.patch("/offer")
async def ice(request: Request):
    body = await request.json()
    await handler.handle_patch_request(SmallWebRTCPatchRequest(
        pc_id=body["pc_id"], candidates=[_candidate(c) for c in body.get("candidates", [])]))
    return {"status": "ok"}


def _candidate(c: dict):
    from pipecat.transports.smallwebrtc.request_handler import IceCandidate

    return IceCandidate(candidate=c.get("candidate", ""), sdp_mid=c.get("sdp_mid") or c.get("sdpMid") or "0",
                        sdp_mline_index=int(c.get("sdp_mline_index", c.get("sdpMLineIndex", 0)) or 0))


async def shutdown() -> None:
    """Called by the brain's lifespan when it stops: end the live calls and close the WebRTC connections."""
    for call in list(CALLS.values()):
        call["task"].cancel()
    await handler.close()
