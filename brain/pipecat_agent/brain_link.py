"""The call's connection to the brain (WebSocket /api/v1/voice/link; protocol in brain/app/api/voice_link.py).

All the logic of a call stays in the brain: what was asked, what may be answered, the keypad check, the fixed
phrases, the audit, the recording, the desk. This class is the voice engine's side of that conversation.

One writer task sends everything in order, so audio frames (every 20 ms, for the recording) never block the
pipeline. Requests that expect one answer ("phrase", "otp", "handoff_timeout") are matched first-in, first-out.
"""

import asyncio
import json
import uuid
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Awaitable, Callable

import websockets
from loguru import logger

CALLER, AGENT, DESK = 1, 2, 3


class BrainUnavailable(RuntimeError):
    pass


class BrainLink:
    def __init__(self, url: str):
        self.url = url
        self._ws = None
        self._out: asyncio.Queue = asyncio.Queue()
        self._turns: dict[str, asyncio.Queue] = {}
        self._waiting: dict[str, deque] = defaultdict(deque)
        self._tasks: list[asyncio.Task] = []
        self.closed = asyncio.Event()
        self.close_reason = ""
        self.on_agent_joined: Callable[[dict], Awaitable[None]] | None = None
        self.on_desk_audio: Callable[[bytes], None] | None = None
        self.on_close: Callable[[str], Awaitable[None]] | None = None
        self.on_prepared: Callable[[dict], None] | None = None  # TURN_COMPLETION=llm: the early reading's verdict

    async def start(self, **start) -> dict:
        try:
            self._ws = await websockets.connect(self.url, max_size=2**22,
                                                open_timeout=10, ping_interval=20)
        except Exception as e:
            raise BrainUnavailable(f"brain link: {type(e).__name__}") from e
        await self._ws.send(json.dumps({"type": "start", "engine": "pipecat", **start}))
        ready = json.loads(await asyncio.wait_for(self._ws.recv(), timeout=10))
        if ready.get("type") != "ready":
            raise BrainUnavailable(ready.get("reason") or ready.get("type") or "not ready")
        self._tasks = [asyncio.create_task(self._writer()), asyncio.create_task(self._reader())]
        return ready

    # ── sending ──

    def _send(self, item) -> None:
        if not self.closed.is_set():
            self._out.put_nowait(item)

    async def _writer(self) -> None:
        try:
            while True:
                item = await self._out.get()
                if item is None:
                    return
                await self._ws.send(item if isinstance(item, bytes) else json.dumps(item, ensure_ascii=False))
        except Exception:
            self.closed.set()

    def caller_audio(self, pcm: bytes) -> None:
        self._send(bytes([CALLER]) + pcm)

    def agent_audio(self, pcm: bytes) -> None:
        self._send(bytes([AGENT]) + pcm)

    def event(self, kind: str, **detail) -> None:
        """The call timeline for the audit: disclosure played, interruptions, unclear speech, errors."""
        self._send({"type": "event", "kind": kind, "detail": detail})

    def voice_timings(self, trace_id: str, timings: dict) -> None:
        self._send({"type": "voice_timings", "trace_id": trace_id, "timings": timings})

    async def turn(self, text: str, timings: dict | None = None, turn_id: str | None = None) -> AsyncIterator[dict]:
        """The caller's words -> the brain's events for this turn (understood, auth, sentence, handoff, done)."""
        turn_id = turn_id or uuid.uuid4().hex[:12]
        queue: asyncio.Queue = asyncio.Queue()
        self._turns[turn_id] = queue
        self._send({"type": "turn", "id": turn_id, "text": text, "timings": timings or {}})
        try:
            while True:
                if self.closed.is_set() and queue.empty():
                    return
                event = await queue.get()
                if event is None:
                    return
                yield event
        finally:
            self._turns.pop(turn_id, None)

    def prepare(self, text: str, judge: bool = False) -> None:
        """The caller paused but may not be finished: the brain reads these words now and uses that reading only if the
        turn that follows has the same understanding input ("" = drop it, the caller spoke again)."""
        self._send({"type": "prepare", "text": text, "judge": judge})  # judge: also say whether the caller finished

    def cancel(self, turn_id: str) -> None:
        self._send({"type": "cancel", "id": turn_id})

    async def _request(self, answer: str, message: dict, timeout: float = 15.0) -> dict:
        future = asyncio.get_running_loop().create_future()
        self._waiting[answer].append(future)
        self._send(message)
        return await asyncio.wait_for(future, timeout)

    async def phrase(self, kind: str, language: str) -> dict:
        return await self._request("phrase", {"type": "phrase", "kind": kind, "language": language})

    async def verify(self, code: str) -> dict:
        """A keypad code: straight to the brain's check. Never logged, never sent to speech-to-text or the LLM."""
        return await self._request("verified", {"type": "otp", "code": code})

    async def handoff_timeout(self, handoff_id: str, language: str) -> dict:
        return await self._request("handoff_timeout", {"type": "handoff_timeout", "handoff_id": handoff_id,
                                                       "language": language}, timeout=30)

    async def close(self, reason: str = "caller hung up") -> None:
        if self._ws is None:
            return
        if not self.closed.is_set():
            self._send({"type": "end", "reason": reason})
        self._out.put_nowait(None)
        try:
            await asyncio.wait_for(asyncio.shield(self._tasks[0]), 2) if self._tasks else None
        except Exception:
            pass
        self.closed.set()
        try:
            await self._ws.close()
        except Exception:
            pass
        for task in self._tasks:
            task.cancel()

    # ── receiving ──

    async def _reader(self) -> None:
        try:
            async for message in self._ws:
                if isinstance(message, bytes):
                    if message[:1] == bytes([DESK]) and self.on_desk_audio:
                        self.on_desk_audio(message[1:])
                    continue
                event = json.loads(message)
                kind = event.get("type")
                if kind == "turn_event":
                    if queue := self._turns.get(event.get("id")):
                        queue.put_nowait(event)
                elif kind == "turn_end":
                    if queue := self._turns.get(event.get("id")):
                        queue.put_nowait(None)
                elif kind == "prepared":  # TURN_COMPLETION=llm: the early reading's verdict
                    if self.on_prepared:
                        self.on_prepared(event)
                elif kind in self._waiting and self._waiting[kind]:
                    future = self._waiting[kind].popleft()
                    if not future.done():
                        future.set_result(event)
                elif kind == "agent_joined" and self.on_agent_joined:
                    await self.on_agent_joined(event)
                elif kind == "close":
                    self.close_reason = event.get("reason", "")
                    if self.on_close:
                        await self.on_close(self.close_reason)
        except websockets.ConnectionClosed:
            pass
        except Exception:
            logger.exception("brain link reader failed")
        finally:
            self.closed.set()
            for queue in self._turns.values():
                queue.put_nowait(None)
            for futures in self._waiting.values():
                for future in futures:
                    if not future.done():
                        future.set_exception(BrainUnavailable("brain link closed"))
