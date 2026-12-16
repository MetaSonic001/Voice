"""The voice test's simulated phone line (tests/voice/engine/phone_line.py): 16 kHz -> 8 kHz G.711 -> 16 kHz, as on a CUBE call."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "voice" / "engine"))
from phone_line import PhoneLine, alaw_decode, alaw_encode, mulaw_decode, mulaw_encode  # noqa: E402

RATE = 16000


def tone(hz: float, seconds: float = 1.0, amp: float = 8000) -> np.ndarray:
    t = np.arange(int(RATE * seconds)) / RATE
    return (amp * np.sin(2 * np.pi * hz * t)).astype(np.int16)


def level_db(x: np.ndarray) -> float:
    x = x.astype(np.float64)[RATE // 10:]  # skip the filters' start-up
    return 20 * np.log10(np.sqrt((x ** 2).mean()) + 1e-9)


def run(line: PhoneLine, x: np.ndarray, frame: int = 320) -> np.ndarray:
    return np.concatenate([line.process(x[i:i + frame]) for i in range(0, len(x), frame)])


def test_g711_reference_values():
    # silence and the extremes, as in every G.711 table
    assert mulaw_encode(np.array([0]))[0] == 0xFF and alaw_encode(np.array([0]))[0] == 0xD5
    assert mulaw_decode(np.array([0xFF]))[0] == 0 and abs(int(alaw_decode(np.array([0xD5]))[0])) <= 8
    assert mulaw_decode(mulaw_encode(np.array([32767])))[0] > 30000
    assert alaw_decode(alaw_encode(np.array([-32768])))[0] < -30000


@pytest.mark.parametrize("encode,decode", [(mulaw_encode, mulaw_decode), (alaw_encode, alaw_decode)])
def test_g711_round_trip_is_close(encode, decode):
    x = np.arange(-32768, 32768, 7, dtype=np.int32)
    err = np.abs(decode(encode(x)).astype(np.int32) - x)
    # G.711 keeps ~4 significant bits: the error grows with the level but stays under ~1/16 of it
    assert (err <= np.maximum(64, np.abs(x) // 16 + 16)).all()


@pytest.mark.parametrize("codec", ["pcmu", "pcma"])
def test_speech_band_passes_and_high_frequencies_are_cut(codec):
    low, high = tone(1000), tone(6000)
    assert abs(level_db(run(PhoneLine(codec), low)) - level_db(low)) < 1.0  # 1 kHz: through, within 1 dB
    assert level_db(run(PhoneLine(codec), high)) < level_db(high) - 30  # 6 kHz: gone, as on a real phone line


def test_frames_keep_their_size_and_edges_are_clean():
    x = tone(700, 2.0)
    framed = run(PhoneLine("pcmu"), x)
    assert len(framed) == len(x)  # 320 samples in, 320 out, every 20 ms frame
    whole = PhoneLine("pcmu").process(x)
    # cutting the call into 20 ms frames changes nothing: the filter state carries over each frame edge
    assert np.array_equal(framed, whole)


def test_each_call_has_its_own_state():
    a, b = PhoneLine("pcma"), PhoneLine("pcma")
    a.process(tone(500, 0.5))
    x = tone(300, 0.1)
    # nothing leaks from another call: b gives exactly what a brand-new line gives
    assert np.array_equal(b.process(x), PhoneLine("pcma").process(x))


def test_unknown_codec_is_refused():
    with pytest.raises(ValueError):
        PhoneLine("g729")
