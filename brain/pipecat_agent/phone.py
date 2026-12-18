"""Phone calls: the media gateway (gateway/: LiveKit server + LiveKit SIP) brings each call in as a LiveKit room.

    Cisco CUBE --SIP + RTP (G.711)--> LiveKit SIP --> a LiveKit room per call
    LiveKit server --webhook "participant_joined" (a SIP caller)--> POST /api/v1/pipecat/livekit/webhook (the brain)
    this service joins the room as the agent (LiveKitTransport) and runs the same pipeline as a browser call,
    with the same brain link (WS /api/v1/voice/link). When either side ends the call, the room is deleted, which
    hangs up the phone line (LiveKit SIP sends the BYE to CUBE).

Nothing here knows about Cisco: the gateway turns SIP into a room, so any SIP source (CUBE, a SIP trunk, a softphone
for testing) works the same way. The keypad code arrives as phone DTMF (RFC 4733 via LiveKit SIP) -> InputDTMFFrame ->
TurnTaker -> the brain's check: never speech-to-text, the LLM or the logs (logs.py drops keypad-tone lines).

The webhook is signed by the gateway with the shared LiveKit key pair (a JWT holding the body's sha256): anything
unsigned is refused, so the endpoint can't be used to make this service join arbitrary rooms.
"""

import asyncio
import time
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from livekit import api
from loguru import logger
from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport
from pipecat.workers.runner import WorkerRunner

from pipecat_agent.brain_link import BrainLink, BrainUnavailable
from pipecat_agent.config import Settings
from pipecat_agent.mixer import CallMixer
from pipecat_agent.pipeline import build, call_models, make_filter

AGENT_IDENTITY = "au-voice-agent"


def caller_number(attributes: dict) -> str | None:
    """The caller's mobile as the bank stores it (last 10 digits), from LiveKit SIP's participant attributes.

    "+919000000101", "09000000101" and "9000000101" all give "9000000101". None when CUBE hid the number (withheld
    caller ID): the agent then asks for the registered mobile, as for a browser call without a number.
    """
    digits = "".join(ch for ch in str(attributes.get("sip.phoneNumber") or "") if ch.isdigit())
    return digits[-10:] if len(digits) >= 10 else None


def is_new_phone_call(event) -> bool:
    """A phone caller has joined a room: the event that starts a call. Everything else is ignored."""
    return (event.event == "participant_joined" and event.participant is not None
            and event.participant.kind == api.ParticipantInfo.Kind.SIP)


def enabled(s: Settings) -> bool:
    """Phone calls are on when the gateway's address and its key pair are all set."""
    return bool(s.livekit_url and s.livekit_api_key.get_secret_value() and s.livekit_api_secret.get_secret_value())


def http_url(url: str) -> str:
    return url.replace("ws://", "http://", 1).replace("wss://", "https://", 1)


def agent_token(s: Settings, room: str) -> str:
    """A token that lets this service into one room only, for the length of one long call."""
    return (api.AccessToken(s.livekit_api_key.get_secret_value(), s.livekit_api_secret.get_secret_value())
            .with_identity(AGENT_IDENTITY).with_name("AU voice agent").with_ttl(timedelta(hours=2))
            .with_grants(api.VideoGrants(room_join=True, room=room)).to_jwt())


def verify(s: Settings, body: str, authorization: str):
    """The webhook event, or an exception if it isn't signed with the gateway's key pair."""
    verifier = api.TokenVerifier(s.livekit_api_key.get_secret_value(), s.livekit_api_secret.get_secret_value())
    return api.WebhookReceiver(verifier).receive(body, authorization)


async def hang_up(s: Settings, room: str) -> None:
    """Delete the room: LiveKit SIP then ends the phone call (BYE to CUBE). Safe to call twice."""
    try:
        async with api.LiveKitAPI(http_url(s.livekit_url), s.livekit_api_key.get_secret_value(),
                                  s.livekit_api_secret.get_secret_value()) as lk:
            await lk.room.delete_room(api.DeleteRoomRequest(room=room))
    except Exception as e:  # the room may already be gone (the caller hung up first)
        logger.info(f"phone call room not deleted: {type(e).__name__}")


def make_router(calls: dict, tasks: set, settings: Settings, modes) -> APIRouter:
    """The webhook route. `calls` / `tasks` are the service's shared call table, so /health and the line limit
    (MAX_LIVE_CALLS) count browser and phone calls together. `modes` describes a call's settings for /health."""
    router = APIRouter()

    @router.post("/livekit/webhook")
    async def webhook(request: Request):
        s = settings
        if not enabled(s):
            raise HTTPException(404, "phone calls are off (LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET)")
        body = (await request.body()).decode("utf-8", errors="replace")
        try:
            event = verify(s, body, request.headers.get("authorization", ""))
        except Exception as e:
            raise HTTPException(401, "webhook not signed by the media gateway") from e
        if not is_new_phone_call(event):
            return {"status": "ignored"}
        room = event.room.name or event.participant.attributes.get("sip.roomName", "")
        if not room.startswith(s.phone_room_prefix):  # not an inbound call (an outbound leg, a test room)
            return {"status": "ignored"}
        if room in calls:  # LiveKit retries a webhook it thinks was missed: one call per room
            return {"status": "already answering"}
        if s.max_live_calls and len(calls) >= s.max_live_calls:
            logger.warning(f"phone call refused: {len(calls)} of {s.max_live_calls} lines in use")
            _spawn(tasks, hang_up(s, room))
            return {"status": "busy"}
        calls[room] = {"task": None, "turn_taker": None, "started": time.time(), "modes": {**modes(s), "via": "phone"}}
        _spawn(tasks, _phone_call(s, room, caller_number(dict(event.participant.attributes)), calls, modes))
        return {"status": "answering"}

    return router


def _spawn(tasks: set, coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    tasks.add(task)
    task.add_done_callback(tasks.discard)
    return task


async def _phone_call(s: Settings, room: str, caller: str | None, calls: dict, modes) -> None:
    """One phone call, start to end: brain link, join the room, run the pipeline, hang up."""
    link = BrainLink(s.link_url)
    reason = "caller hung up"
    try:
        try:
            ready = await link.start(caller_number=caller, language=s.phone_language)
        except BrainUnavailable as e:
            logger.error(f"phone call not answered: the brain is not reachable or busy ({e})")
            reason = "brain unavailable"
            return
        models = await call_models(s)  # off the event loop: the other live calls keep their audio
        mixer = CallMixer(on_played=link.agent_audio, music_rate=s.audio_rate)
        transport = LiveKitTransport(s.livekit_url, agent_token(s, room), room, LiveKitParams(
            audio_in_enabled=True, audio_out_enabled=True, audio_in_sample_rate=s.audio_rate,
            audio_out_sample_rate=s.audio_rate, audio_in_filter=make_filter(s), audio_out_mixer=mixer,
            audio_in_user_tracks=False))  # one caller per room: one mixed stream, as a browser call gives
        worker, turn_taker = build(transport, s, link, ready, mixer, **models)
        link.on_agent_joined = turn_taker.agent_joined
        link.on_desk_audio = mixer.feed_desk
        link.on_close = turn_taker.end_call
        calls[room].update(turn_taker=turn_taker, session_id=ready["session_id"])

        @transport.event_handler("on_first_participant_joined")
        async def joined(transport, participant_id):
            await turn_taker.begin()  # the greeting; the caller is already on the line

        @transport.event_handler("on_participant_disconnected")
        async def left(transport, participant_id):
            turn_taker.end_reason = turn_taker.end_reason or "caller hung up"
            await worker.cancel(reason="caller hung up")

        runner = WorkerRunner(handle_sigint=False)
        await runner.add_workers(worker)
        await runner.run()
        reason = turn_taker.end_reason or reason
    except Exception:
        logger.exception("phone call failed")
        reason = "call failed"
    finally:
        calls.pop(room, None)
        await link.close(reason)
        await hang_up(s, room)
