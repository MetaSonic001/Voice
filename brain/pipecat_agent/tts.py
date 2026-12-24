"""Sarvam text-to-speech that does not lose a sentence.

Sometimes a sentence is sent and no audio ever comes back (call 3fb137b3, 24 Dec: "How long do you want to keep the FD?"
was never heard, and both Sarvam connections dropped 12 s later: the line was already dead). Pipecat waits 3 s, logs it and
goes on, so the caller hears silence and does not know they were asked something. Here that sentence is said again, once, on
a new connection. The sentences after it are still held back by Pipecat at that moment, so the order is kept. A sentence the
caller interrupted, or one that played even partly, is never repeated.
"""

from loguru import logger
from pipecat.frames.frames import TTSAudioRawFrame, TTSStartedFrame
from pipecat.services.sarvam.tts import SarvamTTSService


class SteadySarvamTTS(SarvamTTSService):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._sent: dict[str, str] = {}  # sentences whose audio has not started, by audio context
        self._again: set[str] = set()  # contexts that are already a second try
        self.said_again = 0

    async def run_tts(self, text: str, context_id: str):
        self._sent[context_id] = f"{self._sent.get(context_id, '')} {text}".strip()
        async for frame in super().run_tts(text, context_id):
            yield frame

    async def append_to_audio_context(self, context_id, frame):
        if isinstance(frame, TTSAudioRawFrame):
            self._sent.pop(context_id, None)  # it is being heard
        await super().append_to_audio_context(context_id, frame)

    async def on_audio_context_interrupted(self, context_id: str):
        self._sent.pop(context_id, None)
        self._again.discard(context_id)
        await super().on_audio_context_interrupted(context_id)

    async def on_audio_context_completed(self, context_id: str):
        await super().on_audio_context_completed(context_id)
        text, second = self._sent.pop(context_id, ""), context_id in self._again
        self._again.discard(context_id)
        if not text or second or not self.is_usable:
            return
        logger.warning("no audio came for a sentence: saying it again on a new connection")
        await self._disconnect()  # the old line may be dead, and must not send this sentence late
        await self._connect()
        again = f"{context_id}-again"
        self._again.add(again)
        self.said_again += 1
        await self.create_audio_context(again)
        await self.append_to_audio_context(again, TTSStartedFrame(context_id=again))
        await self._synthesize_text(text, again)
