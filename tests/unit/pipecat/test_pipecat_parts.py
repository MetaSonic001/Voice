"""Small pieces: the copied turn rules, log redaction, the mixer, settings."""

import asyncio
from pathlib import Path

import numpy as np
import pytest

from pipecat_agent import rules
from pipecat_agent.config import load
from pipecat_agent.logs import redact
from pipecat_agent.mixer import CallMixer
from pipecat_agent.testing import tone

BRAIN_RULES = Path(__file__).resolve().parents[3] / "brain" / "app" / "voice" / "turntaking.py"  # brain/app: the built-in engine


@pytest.mark.skipif(not BRAIN_RULES.exists(), reason="the built-in engine was removed")
def test_rules_are_the_brains_rules():
    ours = Path(rules.__file__).read_text(encoding="utf-8").split('"""', 2)[2]
    theirs = BRAIN_RULES.read_text(encoding="utf-8").split('"""', 2)[2]
    assert ours.strip() == theirs.strip()


def test_rules_behave():
    assert rules.classify_barge("haan", 0.0, "Your balance is ten thousand") == "backchannel"
    assert rules.classify_barge("ruko", 0.0, "Your balance") == "interrupt"
    assert rules.classify_barge("your balance is ten thousand", 0.0, "Your balance is ten thousand") == "echo"
    assert rules.incomplete("mujhe FD ke baare mein poochna tha aur")


def test_logs_mask_numbers_and_emails():
    line = redact("Transcription: [my code is 482913 and card 4111 1111 1111 1111, mail ravi@example.com]")
    assert "482913" not in line and "4111" not in line and "ravi@" not in line
    assert redact("FD for 2 years at 7.5%") == "FD for 2 years at 7.5%"  # short numbers stay readable


def test_mixer_ducks_plays_music_under_silence_and_reports_what_was_played():
    played = []
    m = CallMixer(on_played=played.append)
    loud = tone(20, amplitude=10000)

    async def go():
        await m.start(16000)
        full = np.abs(np.frombuffer(await m.mix(loud), dtype=np.int16)).max()
        m.duck(0.3)
        await m.mix(loud)  # the ramp
        ducked = np.abs(np.frombuffer(await m.mix(loud), dtype=np.int16)).max()
        assert ducked < full * 0.35
        assert not (await m.mix(bytes(640))).strip(b"\x00")  # silence stays silence
        m.set_hold(True)
        assert (await m.mix(bytes(640))).strip(b"\x00")  # music under silence
        m.set_hold(False)
        m.feed_desk(tone(20, freq=600))
        assert (await m.mix(bytes(640))).strip(b"\x00")  # the desk person's voice

    asyncio.run(go())
    assert len(played) == 5  # every chunk with sound was reported for the recording


def test_settings_fall_back_safely():
    s = load(stt_provider="whisper-local", turn_mode="sarvam_vad")
    assert s.stt_provider == "sarvam"
    s = load(stt_provider="groq", turn_mode="sarvam_vad")
    assert s.turn_mode == "smart_turn"  # Sarvam's VAD needs Sarvam's realtime STT
    assert load(brain_url="https://brain.example").link_url == "wss://brain.example/api/v1/voice/link"


def test_same_sarvam_sockets_and_names_as_the_brain():
    from pipecat_agent.pipeline import make_stt, make_turn_strategies

    s = load(stt_provider="sarvam_realtime", tts_provider="sarvam_ws", sarvam_api_key="k", turn_mode="smart_turn")
    assert (s.stt_provider, s.tts_provider, s.sarvam_stt_model) == ("sarvam", "sarvam", "saaras:v4")
    stt = make_stt(s)
    assert type(stt).__name__ == "SarvamRealtimeSTTService"  # the realtime socket, not the legacy one
    assert stt._endpointing == "manual" and stt._settings.model == "saaras:v4" and stt._settings.stream_type == "fast"

    v = load(stt_provider="sarvam", sarvam_api_key="k", turn_mode="sarvam_vad", sarvam_vad_silence_ms=600)
    stt = make_stt(v)
    assert stt._endpointing == "vad" and stt._settings.silence_duration_ms == 600
    strategies = make_turn_strategies(v)
    assert [type(x).__name__ for x in strategies.start] == ["ExternalUserTurnStartStrategy"]  # Sarvam decides the turn
    assert load(sarvam_stt_model="saaras:v9").sarvam_stt_model == "saaras:v4"


def test_silero_stays_as_a_sensor_with_sarvam_vad():
    import inspect

    from pipecat_agent import pipeline

    source = inspect.getsource(pipeline.build)
    assert "VADProcessor(" in source and 'if s.turn_mode != "sarvam_vad"' not in source
