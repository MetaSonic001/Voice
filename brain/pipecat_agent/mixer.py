"""The last step before audio leaves for the caller: Pipecat's output transport calls `mix()` with each 10-20 ms
chunk at the moment it is sent, also when there is nothing to say (a chunk of silence).

That moment is the right place for four things that must follow what the caller actually hears, not what the TTS
made earlier (TTS runs ahead of playback, so a filter in the pipeline would act seconds late):
- **ducking**: while a possible interruption is checked, the agent keeps talking at 30% volume, never a silent gap;
- **hold music**: under silence only, so the "thank you for waiting" line is heard clearly;
- **the person at the desk**: their audio is mixed in when they take the call;
- **the recording**: what was played is reported, so the agent channel lines up with the caller's.
"""

from collections.abc import Callable

import numpy as np
from pipecat.audio.mixers.base_audio_mixer import BaseAudioMixer
from pipecat.frames.frames import MixerControlFrame, MixerEnableFrame

from pipecat_agent.assets import hold_music


class CallMixer(BaseAudioMixer):
    def __init__(self, on_played: Callable[[bytes], None] | None = None, music_rate: int = 16000):
        self.on_played = on_played
        self.target_gain = self.gain = 1.0
        self.hold = False
        self.enabled = True
        self._music = np.frombuffer(hold_music(music_rate), dtype=np.int16).astype(np.float32)
        self._music_at = 0
        self._desk = bytearray()
        self.rate = music_rate

    async def start(self, sample_rate: int):
        self.rate = sample_rate
        if sample_rate != 16000:  # the music is made at the output rate
            self._music = np.frombuffer(hold_music(sample_rate), dtype=np.int16).astype(np.float32)

    async def stop(self):
        pass

    async def process_frame(self, frame: MixerControlFrame):
        if isinstance(frame, MixerEnableFrame):
            self.enabled = frame.enable

    # controls, called directly by the turn-taker (no frame queue in between, so they act on the next chunk)
    def duck(self, gain: float) -> None:
        self.target_gain = gain

    def set_hold(self, on: bool) -> None:
        self.hold = on

    def feed_desk(self, pcm: bytes) -> None:
        if len(self._desk) < self.rate * 2 * 2:  # keep at most 2 s queued (a stalled desk must not grow memory)
            self._desk += pcm

    def clear_desk(self) -> None:
        self._desk.clear()

    async def mix(self, audio: bytes) -> bytes:
        samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32)
        n = len(samples)
        if not n:
            return audio
        silent = not samples.any()
        if self.target_gain != 1.0 or self.gain != 1.0:  # a short ramp: no click when the volume changes
            ramp = np.linspace(self.gain, self.target_gain, n, dtype=np.float32)
            samples *= ramp
            self.gain = self.target_gain
        added = False
        if self._desk:
            take = min(len(self._desk), n * 2)
            desk = np.frombuffer(bytes(self._desk[:take]), dtype=np.int16).astype(np.float32)
            del self._desk[:take]
            samples[: len(desk)] += desk
            added = True
        elif self.hold and silent and self.enabled:
            end = self._music_at + n
            chunk = np.take(self._music, np.arange(self._music_at, end), mode="wrap")
            self._music_at = end % len(self._music)
            samples += chunk
            added = True
        out = np.clip(samples, -32768, 32767).astype(np.int16).tobytes()
        if self.on_played and (added or not silent):
            self.on_played(out)
        return out
