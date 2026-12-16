"""A simulated phone line for the voice test: 16 kHz audio -> 8 kHz G.711 -> back to 16 kHz.

Why: real phone calls reach us from Cisco CUBE as G.711 (PCMU or PCMA) at 8 kHz. LiveKit SIP and the LiveKit SDK turn
that back into the 16 kHz PCM16 our voice core runs on, so the core never changes: it only gets audio with nothing
above ~3.6 kHz and G.711's 8-bit quantisation noise. This module puts the test calls through the same loss, so the
voice test can show what phone audio does to speech-to-text, Silero, Smart Turn and talk-overs (pending-work C4)
without a phone line.

    line = PhoneLine("pcmu")          # one per direction per call: it keeps the filter state between frames
    out = line.process(frame_16k)     # int16 in, int16 out, same rate; a 320-sample frame gives 320 samples back

What it does, per call and per direction (state kept between frames, so frame edges add no clicks):
  1. low-pass at 3.6 kHz (95-tap windowed sinc) and keep every second sample: 16 kHz -> 8 kHz;
  2. G.711 encode and decode (mu-law for PCMU, A-law for PCMA), the ITU-T G.711 tables;
  3. put a zero between samples and low-pass again: 8 kHz -> 16 kHz.
The two filters add about 6 ms of delay (47 samples each at 16 kHz), small next to a phone network's own.

Only numpy (Python's audioop, which had G.711, was removed in Python 3.13).
"""

import numpy as np

RATE = 16000
CUTOFF_HZ = 3600  # what a narrowband phone channel carries (G.711 at 8 kHz: nothing above 4 kHz)
TAPS = 95  # odd: a whole-sample delay of 47 samples (~2.9 ms) per filter


def _lowpass(taps: int = TAPS, cutoff_hz: float = CUTOFF_HZ, rate: int = RATE) -> np.ndarray:
    n = np.arange(taps) - (taps - 1) / 2
    h = 2 * cutoff_hz / rate * np.sinc(2 * cutoff_hz / rate * n) * np.hamming(taps)
    return h / h.sum()  # unity gain at 0 Hz


# ── G.711 (ITU-T G.711; the same tables as the classic Sun g711.c) ──

_MU_BIAS, _MU_CLIP = 0x84, 32635


def mulaw_encode(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.int32)
    sign = (x < 0).astype(np.int32)
    mag = np.minimum(np.abs(x), _MU_CLIP) + _MU_BIAS
    exponent = np.clip(np.floor(np.log2(mag)).astype(np.int32) - 7, 0, 7)
    mantissa = (mag >> (exponent + 3)) & 0x0F
    return (~((sign << 7) | (exponent << 4) | mantissa) & 0xFF).astype(np.uint8)


def mulaw_decode(b: np.ndarray) -> np.ndarray:
    b = ~np.asarray(b, dtype=np.int32) & 0xFF
    exponent, mantissa = (b >> 4) & 0x07, b & 0x0F
    mag = (((mantissa << 3) + _MU_BIAS) << exponent) - _MU_BIAS
    return np.where(b & 0x80, -mag, mag).astype(np.int16)


_A_SEG_END = np.array([0x1F, 0x3F, 0x7F, 0xFF, 0x1FF, 0x3FF, 0x7FF, 0xFFF])


def alaw_encode(x: np.ndarray) -> np.ndarray:
    v = np.asarray(x, dtype=np.int32) >> 3  # 13-bit
    mask = np.where(v >= 0, 0xD5, 0x55)
    v = np.where(v >= 0, v, -v - 1)
    seg = np.searchsorted(_A_SEG_END, v)  # first segment whose end is >= v
    low = np.where(seg < 2, (v >> 1) & 0x0F, (v >> np.maximum(seg, 1)) & 0x0F)
    a = np.where(seg >= 8, 0x7F, (np.minimum(seg, 7) << 4) | low)
    return (a ^ mask).astype(np.uint8)


def alaw_decode(b: np.ndarray) -> np.ndarray:
    a = np.asarray(b, dtype=np.int32) ^ 0x55
    t = (a & 0x0F) << 4
    seg = (a & 0x70) >> 4
    t = np.where(seg == 0, t + 8, t + 0x108)
    t = np.where(seg > 1, t << np.maximum(seg - 1, 0), t)
    return np.where(a & 0x80, t, -t).astype(np.int16)


CODECS = {"pcmu": (mulaw_encode, mulaw_decode), "pcma": (alaw_encode, alaw_decode)}


class PhoneLine:
    """One direction of one call's phone line. Keep one instance per direction per call (it holds filter state)."""

    def __init__(self, codec: str = "pcmu"):
        if codec not in CODECS:
            raise ValueError(f"codec must be one of {', '.join(CODECS)}")
        self.codec = codec
        self._encode, self._decode = CODECS[codec]
        self._h = _lowpass()
        self._down_hist = np.zeros(TAPS - 1)  # the last 16 kHz input samples, for the next frame's filter
        self._up_hist = np.zeros(TAPS - 1)
        self._n = 0  # 16 kHz samples seen so far: which of the next ones fall on the 8 kHz grid

    def process(self, pcm16k: np.ndarray) -> np.ndarray:
        x = np.asarray(pcm16k, dtype=np.float64).reshape(-1)
        if not len(x):
            return np.zeros(0, np.int16)
        # 1. 16 kHz -> 8 kHz: low-pass, then keep the samples on the even 16 kHz grid
        buf = np.concatenate([self._down_hist, x])
        filtered = np.convolve(buf, self._h, mode="valid")  # one output per input sample
        self._down_hist = buf[-(TAPS - 1):]
        start = (-self._n) % 2
        self._n += len(x)
        narrow = np.clip(np.round(filtered[start::2]), -32768, 32767).astype(np.int16)
        # 2. what the line carries: G.711, 8 bits a sample
        narrow = self._decode(self._encode(narrow)).astype(np.float64)
        # 3. 8 kHz -> 16 kHz: a zero between samples, low-pass (x2 to keep the level)
        up = np.zeros(2 * len(narrow))
        up[::2] = narrow * 2
        buf = np.concatenate([self._up_hist, up])
        out = np.convolve(buf, self._h, mode="valid")
        self._up_hist = buf[-(TAPS - 1):]
        return np.clip(np.round(out), -32768, 32767).astype(np.int16)
