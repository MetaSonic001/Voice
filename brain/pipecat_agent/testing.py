"""Offline pieces to run the real Pipecat pipeline without a browser, a brain or paid speech services.

Used by tests/ and by bench/ (the side-by-side comparison with the built-in engine):
- BenchTransport: audio goes in when the test feeds it; audio goes out at real-time speed (like a phone or a
  speaker), so Pipecat's bot-speaking, interruption and mixer timing behave as on a real call.
- ScriptSTT: speech-to-text from a script. It is told, by the bench, what the caller said in each stretch of the
  timeline, and returns the words of the stretches its audio segment covers (like a perfect recogniser).
- ToneTTS: "speech" as a quiet tone, 100 ms per word (the brain's FakeTTS length rule).
- FakeLink: the brain, scripted: answers, keypad codes, phrases, desk events, and a record of what it was asked.
"""

import asyncio
import time
from collections.abc import AsyncGenerator, Callable

import numpy as np
from pipecat.frames.frames import (
    Frame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
    OutputTransportMessageFrame,
    OutputTransportMessageUrgentFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
)
from pipecat.processors.frame_processor import FrameProcessorSetup
from pipecat.services.settings import STTSettings, TTSSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.services.tts_service import TTSService
from pipecat.transports.base_input import BaseInputTransport
from pipecat.transports.base_output import BaseOutputTransport
from pipecat.transports.base_transport import BaseTransport, TransportParams
from pipecat.utils.time import time_now_iso8601

RATE = 16000


def tone(ms: int, freq: int = 300, amplitude: int = 6000, rate: int = RATE) -> bytes:
    t = np.arange(int(rate * ms / 1000)) / rate
    return (np.sin(2 * np.pi * freq * t) * amplitude).astype(np.int16).tobytes()


def silence(ms: int, rate: int = RATE) -> bytes:
    return bytes(int(rate * ms / 1000) * 2)


class BenchInput(BaseInputTransport):
    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def feed(self, pcm: bytes, rate: int = RATE) -> None:
        await self.push_audio_frame(InputAudioRawFrame(audio=pcm, sample_rate=rate, num_channels=1))


class BenchOutput(BaseOutputTransport):
    def __init__(self, params: TransportParams, **kwargs):
        super().__init__(params, **kwargs)
        self.played: list[tuple[float, bytes]] = []  # (monotonic time, audio) of every non-silent chunk
        self.messages: list[dict] = []
        self._interval = 0.0
        self._next_send = 0.0

    async def setup(self, setup: FrameProcessorSetup):
        await super().setup(setup)
        self._interval = self.audio_chunk_size / (self.sample_rate * 2)

    async def start(self, frame):
        await super().start(frame)
        await self.set_transport_ready(frame)

    async def send_message(self, frame: OutputTransportMessageFrame | OutputTransportMessageUrgentFrame):
        self.messages.append(frame.message)

    async def write_audio_frame(self, frame: OutputAudioRawFrame) -> bool:
        if np.frombuffer(frame.audio, dtype=np.int16).any():
            self.played.append((time.monotonic(), frame.audio))
        now = time.monotonic()  # play at real-time speed, like an audio device
        wait = max(0.0, self._next_send - now)
        await asyncio.sleep(wait)
        self._next_send = (time.monotonic() if wait == 0 else self._next_send) + self._interval
        return True


class BenchTransport(BaseTransport):
    def __init__(self, params: TransportParams):
        super().__init__()
        self._in = BenchInput(params, name="bench-in")
        self._out = BenchOutput(params, name="bench-out")

    def input(self) -> BenchInput:
        return self._in

    def output(self) -> BenchOutput:
        return self._out


class ScriptSTT(SegmentedSTTService):
    """`oracle(start_s, end_s) -> text`: what the caller said between two points of the bench timeline."""

    def __init__(self, oracle: Callable[[float, float], str], clock: Callable[[], float], delay_s: float = 0.15, **kwargs):
        super().__init__(sample_rate=RATE, trailing_silence_secs=0.0, ttfs_p99_latency=0.5,
                         settings=STTSettings(model=None, language=None), **kwargs)
        self.oracle, self.clock, self.delay_s = oracle, clock, delay_s
        self.calls: list[tuple[float, float, str]] = []

    @property
    def wants_wav_segments(self) -> bool:
        return False

    async def run_stt(self, audio: bytes) -> AsyncGenerator[Frame, None]:
        end = self.clock() - 0.2  # the VAD stopped 0.2 s after the speech did
        start = end - len(audio) / 2 / RATE
        text = self.oracle(start, end)
        self.calls.append((round(start, 2), round(end, 2), text))
        await asyncio.sleep(self.delay_s)
        yield TranscriptionFrame(text, "caller", time_now_iso8601(), finalized=True)


class ToneTTS(TTSService):
    def __init__(self, ms_per_word: int = 100, **kwargs):
        super().__init__(sample_rate=RATE, push_start_frame=True, push_stop_frames=True,
                         settings=TTSSettings(model=None, voice=None, language=None), **kwargs)
        self.ms_per_word = ms_per_word
        self.spoken: list[str] = []

    def can_generate_metrics(self) -> bool:
        return False

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame, None]:
        self.spoken.append(text)
        audio = tone(max(200, len(text.split()) * self.ms_per_word), freq=180, amplitude=1500)
        for i in range(0, len(audio), 3200):
            yield TTSAudioRawFrame(audio[i:i + 3200], RATE, 1, context_id=context_id)


class FakeLink:
    """The brain, scripted. `answers`: question -> list of sentences (default one sentence)."""

    def __init__(self, answers: dict | None = None, think_s: float = 0.3, default=("Ten thousand rupees.",)):
        self.answers, self.think_s, self.default = answers or {}, think_s, list(default)
        self.questions: list[str] = []
        self.timings: list[dict] = []
        self.events: list[tuple[str, dict]] = []
        self.cancelled: list[str] = []
        self.prepared: list[str] = []
        self.turn_timings: list[dict] = []
        self.codes: list[str] = []
        self.caller_bytes = 0
        self.agent_bytes = 0
        self.closed = asyncio.Event()
        self.close_reason = ""
        self.on_agent_joined = self.on_desk_audio = self.on_close = self.on_prepared = None
        self.complete: set[str] = set()  # TURN_COMPLETION=llm: words the scripted brain calls a finished turn
        self.incomplete: set[str] = set()  # ... and words it calls unfinished
        self.handoff_after: set[str] = set()

    async def start(self, **start) -> dict:
        return {"type": "ready", "session_id": "bench", "language": "en",
                "greeting": {"text": "Hello", "speech": "Hello", "language": "en"}}

    def caller_audio(self, pcm: bytes) -> None:
        self.caller_bytes += len(pcm)

    def agent_audio(self, pcm: bytes) -> None:
        self.agent_bytes += len(pcm)

    def event(self, kind: str, **detail) -> None:
        self.events.append((kind, detail))

    def voice_timings(self, trace_id: str, timings: dict) -> None:
        self.timings.append(timings)

    def prepare(self, text: str, judge: bool = False) -> None:
        self.prepared.append(text)
        if text and self.on_prepared and text in self.complete:
            asyncio.get_running_loop().call_later(self.think_s, self.on_prepared,
                                                  {"type": "prepared", "text": text, "complete": True})

    def cancel(self, turn_id: str) -> None:
        self.cancelled.append(turn_id)

    async def turn(self, text: str, timings: dict | None = None, turn_id: str | None = None):
        self.questions.append(text)
        self.turn_timings.append(dict(timings or {}))
        if text in self.incomplete and not (timings or {}).get("turn_final"):
            await asyncio.sleep(self.think_s)
            yield {"kind": "incomplete", "language": "en"}
            return
        yield {"kind": "understood", "language": "en"}
        await asyncio.sleep(self.think_s)
        for sentence in self.answers.get(text, self.default):
            yield {"kind": "sentence", "text": sentence, "speech": sentence, "language": "en"}
        if text in self.handoff_after:
            yield {"kind": "handoff", "handoff": {"id": "h1", "department": "fraud", "name": "Fraud team"}}
        yield {"kind": "done", "trace_id": f"trace-{len(self.questions)}", "outcome": "answered", "language": "en"}

    async def phrase(self, kind: str, language: str) -> dict:
        return {"kind": kind, "text": f"[{kind}]", "speech": f"phrase {kind}", "language": language}

    async def verify(self, code: str) -> dict:
        self.codes.append(code)
        ok = code == "123456"
        return {"auth": {"status": "verified" if ok else "invalid"}, "text": "You are verified." if ok else "Wrong code.",
                "speech": "You are verified." if ok else "Wrong code.", "language": "en",
                "pending_question": "What is my balance?" if ok else None}

    async def handoff_timeout(self, handoff_id: str, language: str) -> dict:
        return {"text": "Nobody is free; we will call you back.", "speech": "Nobody is free.", "language": language}

    async def close(self, reason: str = "") -> None:
        self.close_reason = reason
        self.closed.set()


class LoudnessVAD:
    """A stand-in for Silero in unit tests, where 'speech' is a tone: loud = speech. Same interface as a Pipecat
    VADAnalyzer (the bench uses the real Silero on real recorded speech)."""

    @staticmethod
    def make(start_secs: float = 0.2, stop_secs: float = 0.2):
        from pipecat.audio.vad.vad_analyzer import VADAnalyzer, VADParams

        class _VAD(VADAnalyzer):
            def num_frames_required(self) -> int:
                return int(self.sample_rate * 0.032)

            def voice_confidence(self, buffer: bytes) -> float:
                a = np.frombuffer(buffer, dtype=np.int16).astype(np.float32)
                return 1.0 if len(a) and np.sqrt(np.mean(a * a)) > 1000 else 0.0

        return _VAD(sample_rate=RATE, params=VADParams(start_secs=start_secs, stop_secs=stop_secs, min_volume=0.0))


class PipecatHarness:
    """The full Pipecat pipeline (pipeline.build) on a BenchTransport with fake speech and a fake brain."""

    def __init__(self, settings, link=None, oracle=None, vad=None, stt=None, tts=None, smart_turn=None, audio_filter=None):
        from pipecat_agent.mixer import CallMixer

        self.s, self.link = settings, link or FakeLink()
        self.t0 = time.monotonic()
        self.oracle = oracle or (lambda a, b: "")
        self.mixer = CallMixer(on_played=self.link.agent_audio)
        self.transport = BenchTransport(TransportParams(audio_in_enabled=True, audio_out_enabled=True,
                                                        audio_in_sample_rate=RATE, audio_out_sample_rate=RATE,
                                                        audio_out_mixer=self.mixer, audio_in_filter=audio_filter))
        self.stt = stt or ScriptSTT(self.oracle, self.clock)
        self.tts = tts or ToneTTS()
        self.vad, self.smart_turn = vad, smart_turn
        self.worker = self.turn_taker = None
        self._task = None

    def clock(self) -> float:
        return time.monotonic() - self.t0

    async def start(self, greet: bool = False, ready: dict | None = None) -> None:
        from pipecat.workers.runner import WorkerRunner

        from pipecat_agent.pipeline import build

        ready = ready or await self.link.start()
        if not greet:
            ready = {**ready, "greeting": None}
        self.worker, self.turn_taker = build(self.transport, self.s, self.link, ready, self.mixer, stt=self.stt,
                                             tts=self.tts, vad=self.vad, smart_turn=self.smart_turn, switch=False)
        self.link.on_agent_joined = self.turn_taker.agent_joined
        self.link.on_desk_audio = self.mixer.feed_desk
        async def _run(worker):
            runner = WorkerRunner(handle_sigint=False)
            await runner.add_workers(worker)
            await runner.run()

        self._task = asyncio.create_task(_run(self.worker))
        await asyncio.sleep(0.5)  # the pipeline starts
        self.t0 = time.monotonic()
        await self.turn_taker.begin()

    async def feed(self, pcm: bytes) -> None:
        """Send caller audio at real-time speed, 20 ms at a time (like a microphone)."""
        step = int(RATE * 0.02) * 2
        start = time.monotonic()
        for n, i in enumerate(range(0, len(pcm), step)):
            await self.transport.input().feed(pcm[i:i + step])
            target = start + (n + 1) * 0.02
            await asyncio.sleep(max(0.0, target - time.monotonic()))

    async def quiet(self, ms: int) -> None:
        await self.feed(silence(ms))

    @property
    def messages(self) -> list[dict]:
        return self.turn_taker.log if self.turn_taker else []

    def kinds(self) -> list[str]:
        return [m["type"] for m in self.messages]

    def played_seconds(self) -> float:
        return sum(len(a) for _, a in self.transport.output().played) / 2 / RATE

    async def stop(self) -> None:
        if self.worker and not self.worker.has_finished():
            await self.worker.cancel()
        if self._task:
            try:
                await asyncio.wait_for(self._task, 5)
            except Exception:
                pass
