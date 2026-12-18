"""The brain's side of a call carried by another voice engine (the Pipecat service in `pipecat/`).

The voice engine owns the audio: listening, turn-taking, interruptions, speech-to-text, text-to-speech. Everything
else stays here, exactly as for the built-in engine: the conversation (`Conversation.turn`), keypad verification,
fixed phrases from the call's content release, the call audit, the encrypted recording, the agent desk, the call
review and the call record file. One WebSocket per call:

  WS /v1/voice/link

Engine -> brain (JSON text):
  {"type":"start","caller_number":..,"language":"en|hi","session_id":..,"session_token":..,"engine":"pipecat"}   first message
  {"type":"turn","id":..,"text":..,"timings":{..}}    the caller's words -> streamed "turn_event"s, then "turn_end"
  {"type":"cancel","id":..}                            the caller interrupted: stop that turn
  {"type":"prepare","text":..}                         the caller paused, maybe not finished: read it early ("" = drop)
                                                        TURN_COMPLETION=llm: answered with {"type":"prepared",
                                                        "text":..,"complete":bool}
  {"type":"otp","code":..}                             keypad code -> "verified" (never STT, LLM or logs)
  {"type":"phrase","kind":..,"language":..}            a fixed line (greeting, reprompt, hold...) -> "phrase"
  {"type":"handoff_timeout","handoff_id":..,"language":..}   nobody picked up -> "handoff_timeout" (text to say)
  {"type":"event","kind":..,"detail":{..}}             call timeline for the audit (interruptions, unclear speech...)
  {"type":"voice_timings","trace_id":..,"timings":{..}}
  {"type":"end","reason":..}
Engine -> brain (binary): 1 byte tag + PCM16 mono at AUDIO_RATE. 0x01 caller audio, 0x02 agent audio as played.
Brain -> engine: "ready", "turn_event", "turn_end", "verified", "phrase", "handoff_timeout", "agent_joined",
  "close" (JSON) and 0x03 + PCM (the person at the desk, to play to the caller).
"""

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import socket_origin_allowed
from app.container import Container
from app.metrics import CALLS_REFUSED, LIVE_CALLS, observe_turn
from app.services.audit import mask_number
from app.services.content import Table, for_session, use
from app.services.live_calls import LIVE_SESSIONS
from app.services.numbers import speech_text

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/voice", tags=["voice"])

CALLER, AGENT, DESK = 1, 2, 3  # binary frame tags
BUSY_CLOSE = 1013
PHRASES = Table("voice")  # brain/content/catalog.json "voice.*": the same lines the built-in engine says
_live = 0  # calls on this link in this process (the built-in engine counts its own; same MAX_LIVE_CALLS limit)
_background: set = set()


def live_calls() -> int:
    return _live


def phrase(kind: str, language: str, variant: int = 0) -> str:
    options = PHRASES[kind]
    text = options.get(language) or options["en"]
    texts = text if isinstance(text, list) else [text]
    return texts[variant % len(texts)]


class LinkedCall:
    """A live call carried by the external engine, as the agent desk sees it (same interface as VoiceSession)."""

    def __init__(self, session_id: str, send_json, send_bytes, recorder=None):
        self.session_id, self._send_json, self._send_bytes, self.recorder = session_id, send_json, send_bytes, recorder
        self.closed = asyncio.Event()
        self.end_reason = ""
        self.mode = "ai"
        self.handoff: dict | None = None
        self._sink = None

    async def close(self, reason: str = "closed") -> None:
        if self.closed.is_set():
            return
        self.end_reason = reason
        try:
            await self._send_json({"type": "close", "reason": reason})
        except Exception:
            pass
        self.closed.set()

    async def connect_agent(self, name: str, sink) -> None:
        self.mode, self._sink = "human", sink
        await self._send_json({"type": "agent_joined", "agent": name, **(self.handoff or {})})

    def agent_audio(self, pcm: bytes) -> None:
        """The person at the desk speaks: sent to the engine, which plays it (and reports it back as agent audio)."""
        if self.mode == "human" and not self.closed.is_set():
            asyncio.ensure_future(self._send_bytes(bytes([DESK]) + pcm))

    async def caller_audio(self, pcm: bytes) -> None:
        if self.recorder:
            self.recorder.caller(pcm)
        if self.mode == "human" and self._sink:
            await self._sink(pcm)


def _turn_event(event, turn_id: str) -> dict:
    out = {"type": "turn_event", "id": turn_id, "kind": event.kind, "language": event.language}
    if event.kind == "sentence":
        out.update(text=event.text, speech=event.speech)
    elif event.kind == "understood":
        out.update(intent=event.intent)
    elif event.kind == "auth":
        out.update(auth=event.auth)
    elif event.kind == "handoff":
        out.update(handoff=event.handoff)
    elif event.kind == "done":
        r = event.reply
        out.update(trace_id=r.trace_id, outcome=r.outcome, citations=[c.get("section") or c.get("source", "") for c in r.citations],
                   language=r.language)
    return out


@router.websocket("/link")
async def link(ws: WebSocket):
    c: Container = ws.app.state.container
    if not socket_origin_allowed(ws):
        await ws.close(code=4401)
        return
    await ws.accept()
    global _live
    limit = c.settings.max_live_calls
    if limit and _live >= limit:
        CALLS_REFUSED.inc()
        logger.warning("linked call refused: %d of %d lines in use", _live, limit)
        await ws.send_text(json.dumps({"type": "busy", "reason": "all lines are busy", "limit": limit}))
        await ws.close(code=BUSY_CLOSE)
        return
    _live += 1
    LIVE_CALLS.inc()
    lock, open_ = asyncio.Lock(), True
    call: LinkedCall | None = None
    turns: dict[str, asyncio.Task] = {}

    async def send_json(event: dict):
        if open_:
            async with lock:
                await ws.send_text(json.dumps(event, ensure_ascii=False, default=str))

    async def send_bytes(data: bytes):
        if open_:
            async with lock:
                await ws.send_bytes(data)

    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), timeout=10))
        if first.get("type") != "start":
            await ws.close(code=4400)
            return
        session_id = first.get("session_id")
        if session_id and c.settings.session_tokens_required and not await asyncio.to_thread(
                c.traces.owns_session, session_id, str(first.get("session_token") or "")):
            await ws.close(code=4403)
            return
        if session_id in LIVE_SESSIONS:
            await ws.close(code=4409)
            return
        if session_id and not c.traces.session_exists(session_id):
            session_id = None
        caller = first.get("caller_number")
        caller = str(caller)[:20] if caller and str(caller).replace("+", "").replace(" ", "").isdigit() else None
        language = first.get("language") if first.get("language") in ("en", "hi") else "hi"
        session_id = session_id or str(c.traces.create_session(first.get("language"), caller)["id"])
        use(for_session(session_id))  # every fixed line of this call from its release (canary or main)
        recorder = None
        if c.settings.record_calls and c.recordings:
            from app.services.recordings import CallRecorder
            recorder = CallRecorder(c.settings.audio_rate)
        call = LinkedCall(session_id, send_json, send_bytes, recorder)
        loop = asyncio.get_running_loop()

        def audit(kind: str, **detail):  # call timeline -> database, off the event loop
            loop.run_in_executor(None, lambda: c.audit.event(session_id, kind, **detail))
            if kind == "error":
                loop.run_in_executor(None, lambda: c.audit.system_error(detail.get("source", "voice"), detail.get("error", ""),
                                                                         session_id))

        if hasattr(c.llm, "warm"):  # the LLM connection opens while the greeting plays, not on the first question
            asyncio.get_running_loop().run_in_executor(None, c.llm.warm)
        asyncio.get_running_loop().run_in_executor(None, c.retriever.warm_for_call)  # and the search model wakes
        audit("call_started", caller=mask_number(caller), language=first.get("language"), recorded=bool(recorder),
              engine=str(first.get("engine") or "external")[:20])
        LIVE_SESSIONS[session_id] = call
        greeting = phrase("greeting", language)
        await send_json({"type": "ready", "session_id": session_id, "sample_rate": c.settings.audio_rate,
                         "language": language, "greeting": {"text": greeting, "speech": speech_text(greeting, language),
                                                            "language": language}})

        async def run_turn(turn_id: str, text: str, timings: dict):
            try:
                async for event in c.conversation.turn(text, session_id, extra_timings=timings):
                    if event.kind == "handoff":
                        call.handoff, call.mode = event.handoff, "hold"
                    await send_json(_turn_event(event, turn_id))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.exception("linked turn failed")
                audit("error", source="reply", error=f"{type(e).__name__}: {e}")
                await send_json({"type": "turn_event", "id": turn_id, "kind": "error"})
            finally:
                turns.pop(turn_id, None)
                try:
                    await send_json({"type": "turn_end", "id": turn_id})
                except Exception:
                    pass

        while not call.closed.is_set():
            receive = asyncio.ensure_future(ws.receive())
            closed = asyncio.ensure_future(call.closed.wait())
            done, _ = await asyncio.wait({receive, closed}, return_when=asyncio.FIRST_COMPLETED)
            if closed in done:
                receive.cancel()
                break
            closed.cancel()
            message = receive.result()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data:
                if data[0] == CALLER:
                    await call.caller_audio(data[1:])
                elif data[0] == AGENT and call.recorder:
                    call.recorder.agent(data[1:])
                continue
            if not message.get("text"):
                continue
            event = json.loads(message["text"])
            kind = event.get("type")
            if kind == "end":
                call.end_reason = str(event.get("reason") or "caller hung up")[:60]
                break
            if kind == "turn" and event.get("text"):
                turn_id = str(event.get("id") or len(turns))[:40]
                timings = event.get("timings") if isinstance(event.get("timings"), dict) else {}
                turns[turn_id] = asyncio.create_task(run_turn(turn_id, str(event["text"])[:1000], timings))
            elif kind == "prepare":  # read-only; the turn uses it only for an identical input (conversation.prepare)
                async def prepare_and_tell(text: str = str(event.get("text") or "")[:1000]):
                    verdict = await c.conversation.prepare(text, session_id, judge=event.get("judge") is True)
                    if verdict and text:  # TURN_COMPLETION=llm: whether these words are a finished turn
                        await send_json({"type": "prepared", "text": text, **verdict})

                prepared = asyncio.create_task(prepare_and_tell())
                prepared.add_done_callback(lambda t: t.cancelled() or t.exception())
            elif kind == "cancel":
                task = turns.get(str(event.get("id")))
                if task and not task.done():
                    task.cancel()
            elif kind == "otp" and c.auth:  # keypad code: straight to verification, never to STT, the LLM or the logs
                auth, text, lang = await c.conversation.verify(session_id, str(event.get("code", ""))[:8])
                pending = auth.pop("pending_question", None)
                await send_json({"type": "verified", "auth": auth, "text": text, "speech": speech_text(text, lang),
                                 "language": lang, "pending_question": pending if auth.get("status") == "verified" else None})
            elif kind == "phrase":
                lang = event.get("language") if event.get("language") in ("en", "hi", "hinglish") else "en"
                pkind = str(event.get("kind") or "")
                if pkind in PHRASES:
                    text = phrase(pkind, lang, int(event.get("variant") or 0))
                    await send_json({"type": "phrase", "kind": pkind, "language": lang, "text": text,
                                     "speech": speech_text(text, lang)})
            elif kind == "handoff_timeout" and call.handoff:
                lang = event.get("language") or "en"
                text = await c.conversation.handoff_timeout(session_id, str(event.get("handoff_id") or call.handoff["id"]), lang)
                call.mode = "ai"
                await send_json({"type": "handoff_timeout", "text": text, "speech": speech_text(text, lang), "language": lang})
            elif kind == "event" and event.get("kind"):
                detail = event.get("detail") if isinstance(event.get("detail"), dict) else {}
                audit(str(event["kind"])[:40], **{str(k)[:40]: v for k, v in detail.items()})
            elif kind == "voice_timings" and event.get("trace_id"):
                timings = event.get("timings") if isinstance(event.get("timings"), dict) else {}
                observe_turn("voice", "-", timings)
                await asyncio.to_thread(c.traces.add_voice_timings, str(event["trace_id"]), timings)
    except (TimeoutError, WebSocketDisconnect, json.JSONDecodeError):
        pass
    except Exception:
        logger.exception("voice link failed")
    finally:
        for task in list(turns.values()):
            task.cancel()
        if call:
            LIVE_SESSIONS.pop(call.session_id, None)
            if not call.closed.is_set():
                call.closed.set()
            if call.handoff and c.handoffs:  # hung up while waiting, or the call with the person ended
                h = await asyncio.to_thread(c.handoffs.get, call.handoff["id"])
                if h and h["status"] in ("waiting", "active"):
                    await asyncio.to_thread(c.handoffs.set_status, h["id"],
                                            "abandoned" if h["status"] == "waiting" else "completed",
                                            **({} if h["status"] == "waiting" else {"disposition": "call ended"}))
        open_ = False
        try:
            await ws.close()
        except Exception:
            pass
        if call:  # audit: end of call, then the recording, the review and the call record (as the built-in engine)
            try:
                reason = {"no_input": "ended: no response from the caller"}.get(call.end_reason, call.end_reason or "caller hung up")
                await asyncio.to_thread(c.audit.end_call, call.session_id, reason)
                if c.reviews and c.settings.judge_mode != "off":
                    task = asyncio.create_task(c.reviews.review(call.session_id))
                    _background.add(task)
                    task.add_done_callback(_background.discard)
                if call.recorder and call.recorder.duration_ms > 500:
                    await asyncio.to_thread(c.recordings.save, call.session_id, "call", call.recorder.stereo(),
                                            c.settings.audio_rate, call.recorder.started_at)
            except Exception:
                logger.exception("saving the call record failed")
            if c.call_records:
                task = asyncio.create_task(asyncio.to_thread(c.call_records.after_call, call.session_id))
                _background.add(task)
                task.add_done_callback(_background.discard)
        _live -= 1
        LIVE_CALLS.dec()
