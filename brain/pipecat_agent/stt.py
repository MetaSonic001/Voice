"""Sarvam realtime speech-to-text that keeps the start of what the caller says.

With endpointing="manual", Sarvam transcribes only the audio sent after our `speech_start`. Pipecat sends that mark
when Silero is sure speech began, which is 0.35-0.45 s after the first sound (Silero waits 0.2 s, plus its own
smoothing). Pipecat streams the audio all the time, so those first words reached Sarvam before the mark and were lost:
"What is the minimum balance" came back as "Is the minimum balance", "FD pe interest" as "Pay interest", and the
first word after every short pause went too (Dec 2026, scratch test on the engine-test clips).

So, between turns the audio is not sent: the last PREROLL seconds are kept. When the turn opens, `speech_start` goes
first, then the kept audio, then the live audio. Nothing waits: the kept audio is sent at once, in 100 ms pieces
(Sarvam's limit on one piece is 500 ms). While no audio is sent, a ping every 15 s keeps the socket open (Sarvam closes
it after 60 s without audio).
"""

import time

from pipecat.frames.frames import Frame, VADUserStartedSpeakingFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

PING_EVERY_S = 15.0
PIECE_S = 0.1


class PrerollSarvamSTT(SarvamRealtimeSTTService):
    def __init__(self, *, preroll_ms: int = 600, **kwargs):
        super().__init__(**kwargs)
        self._preroll_ms = max(0, int(preroll_ms))
        self._kept = bytearray()
        self._last_ping = time.monotonic()

    def _keep_bytes(self) -> int:
        return int(self.sample_rate * 2 * self._preroll_ms / 1000) if self.sample_rate else 0

    async def run_stt(self, audio: bytes):
        if self._endpointing != "manual" or self._manual_turn_open or not self._preroll_ms:
            async for frame in super().run_stt(audio):
                yield frame
            return
        self._kept.extend(audio)
        extra = len(self._kept) - self._keep_bytes()
        if extra > 0:
            del self._kept[:extra]
        now = time.monotonic()
        if now - self._last_ping >= PING_EVERY_S and self._is_websocket_open():
            self._last_ping = now
            await self._send_json({"event": "ping"})
        yield None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)  # sends speech_start on VADUserStartedSpeakingFrame
        if isinstance(frame, VADUserStartedSpeakingFrame) and self._endpointing == "manual" and self._kept:
            kept, self._kept = bytes(self._kept), bytearray()
            piece = max(2, int(self.sample_rate * 2 * PIECE_S)) if self.sample_rate else len(kept)
            for i in range(0, len(kept), piece):
                if not self._is_websocket_open():
                    break
                await self._send_audio_chunk(kept[i:i + piece])
