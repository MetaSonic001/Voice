"""Sarvam over WebSockets: the realtime STT stream and the TTS socket.

1. Protocol: SarvamRealtimeSTT and SarvamWebSocketTTS against a local WebSocket server that speaks Sarvam's messages.
2. The built-in session in streaming mode: the turn-taking scenarios of test_voice_session run again with the real
   SarvamSTTStream over an in-memory socket (FakeStreamingSTT) and a per-call TTS session (FakeSocketTTS).
3. Fallbacks: a silent or refused stream, and a broken TTS socket, still give the caller an answer.
No network, no keys.
"""

import asyncio
import base64
import json
import struct
from urllib.parse import parse_qs, urlparse

import pytest

import tests.integration.brain.test_voice_session as scenarios
from app.voice.audio import tone
from app.voice.providers import SarvamRealtimeSTT, SarvamWebSocketTTS
from tests.kit.fakes import FakeSocketTTS, FakeStreamingSTT, dominant_hz
from tests.integration.brain.test_voice_session import Q, RATE, SCRIPT, Harness, StubBrain, quiet, speech


# ───────── 1. protocol against a local server ─────────

async def _serve(handler):
    from websockets.asyncio.server import serve

    server = await serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"ws://127.0.0.1:{port}"


async def test_realtime_stt_protocol():
    seen = {}

    async def handler(ws):
        seen["query"] = parse_qs(urlparse(ws.request.path).query)
        seen["key"] = ws.request.headers.get("API-SUBSCRIPTION-KEY")
        await ws.send(json.dumps({"type": "events", "event": "session.begin"}))
        audio, events = bytearray(), []
        async for raw in ws:
            msg = json.loads(raw)
            events.append(msg["event"])
            if msg["event"] == "audio_input":
                audio += base64.b64decode(msg["audio"])
            elif msg["event"] == "speech_end":
                seen["hz"] = dominant_hz(bytes(audio), RATE)
                await ws.send(json.dumps({"event": "transcript.final", "text": "namaste ji", "language_code": "hi-IN"}))
            elif msg["event"] == "end":
                break
        seen["events"] = events

    server, url = await _serve(handler)
    try:
        stt = SarvamRealtimeSTT("test-key", keyterms=["AU Bank", "FD"], url=url)
        result = await stt.transcribe(tone(600, RATE, freq=700, amplitude=6000), RATE)
    finally:
        server.close()
        await server.wait_closed()
    assert result.text == "namaste ji" and result.language == "hi"
    assert seen["key"] == "test-key"
    q = seen["query"]
    assert q["model"] == ["saaras:v4"] and q["endpointing"] == ["manual"] and q["mode"] == ["codemix"]
    assert q["stream_type"] == ["fast"] and q["sample_rate"] == ["16000"] and json.loads(q["keyterms"][0]) == ["AU Bank", "FD"]
    assert seen["hz"] == 700
    assert seen["events"][0] == "speech_start" and "speech_end" in seen["events"]


def _wav(pcm: bytes) -> bytes:
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16)
    return header + b"data" + struct.pack("<I", len(pcm)) + pcm


async def test_websocket_tts_session_reuses_one_socket_and_replaces_it_after_a_cut():
    log = {"connections": 0, "configs": [], "texts": []}
    pcm = tone(200, RATE, freq=440, amplitude=3000)

    async def handler(ws):
        log["connections"] += 1
        log["key"] = ws.request.headers.get("api-subscription-key")
        log["path"] = ws.request.path
        async for raw in ws:
            msg = json.loads(raw)
            if msg["type"] == "config":
                log["configs"].append(msg["data"])
            elif msg["type"] == "text":
                log["texts"].append(msg["data"]["text"])
            elif msg["type"] == "flush":
                body = _wav(pcm)
                for part in (body[:101], body[101:]):  # odd split: the session must keep samples whole
                    await ws.send(json.dumps({"type": "audio", "data": {"audio": base64.b64encode(part).decode()}}))
                    await asyncio.sleep(0.01)
                await ws.send(json.dumps({"type": "event", "data": {"event_type": "final"}}))

    server, url = await _serve(handler)
    tts = SarvamWebSocketTTS("test-key", RATE, url=url)
    session = tts.open_session()
    try:
        await session.connect()
        one = b"".join([c async for c in session.stream("Hello there.", "en")])
        two = b"".join([c async for c in session.stream("Second sentence.", "en")])
        assert one == pcm and two == pcm
        assert log["connections"] == 1 and len(log["configs"]) == 1  # one socket, configured once per language
        cfg = log["configs"][0]
        assert cfg["target_language_code"] == "en-IN" and cfg["output_audio_codec"] == "linear16"
        assert cfg["speech_sample_rate"] == "16000" and log["key"] == "test-key"
        assert "model=bulbul:v4-flash" in log["path"] and "send_completion_event=true" in log["path"]

        async for _ in session.stream("Cut off by the caller.", "hi"):  # interrupted after the first chunk
            break
        three = b"".join([c async for c in session.stream("After the cut.", "hi")])
        assert three == pcm
        assert log["connections"] == 2  # audio still in flight on the old socket: a fresh one
    finally:
        await session.close()
        server.close()
        await server.wait_closed()


async def test_websocket_tts_error_message_is_a_tts_error():
    async def handler(ws):
        async for raw in ws:
            if json.loads(raw)["type"] == "flush":
                await ws.send(json.dumps({"type": "error", "data": {"message": "no credits",
                                                                     "code": "insufficient_quota_error"}}))

    server, url = await _serve(handler)
    tts = SarvamWebSocketTTS("test-key", RATE, url=url)
    try:
        with pytest.raises(Exception) as err:
            async for _ in tts.stream("Hello.", "en"):
                pass
        assert getattr(err.value, "out_of_credit", False)
    finally:
        server.close()
        await server.wait_closed()


# ───────── 2. the session's scenarios, streaming ─────────

@pytest.fixture
def streaming(monkeypatch):
    """Every Harness in test_voice_session now builds a streaming STT and a socket TTS."""
    monkeypatch.setattr(scenarios, "FakeSTT", FakeStreamingSTT)
    monkeypatch.setattr(scenarios, "FakeTTS", FakeSocketTTS)


SCENARIOS = [
    (scenarios.test_question_gets_spoken_answer_with_metrics, ()),
    (scenarios.test_short_clicks_are_not_speech, ()),
    (scenarios.test_noise_that_passes_vad_is_ignored_after_stt, ()),
    (scenarios.test_slow_speaker_pause_after_and_is_one_turn, ()),
    (scenarios.test_real_barge_in_stops_agent_and_takes_new_question, ()),
    (scenarios.test_false_barge_ins_resume_the_agent, (500, "backchannel")),
    (scenarios.test_false_barge_ins_resume_the_agent, (900, "noise")),
    (scenarios.test_false_barge_ins_resume_the_agent, (1700, "echo")),
    (scenarios.test_stop_word_alone_silences_agent_and_listens, ()),
    (scenarios.test_correction_while_thinking_merges_with_previous_question, ()),
    (scenarios.test_greeting_plays_and_can_be_interrupted, ()),
    (scenarios.test_after_verification_the_answer_follows_right_behind, ()),
]  # (not the unclear-speech test: it scripts Whisper's confidence signals, which the stream does not report)


@pytest.mark.parametrize("scenario,args", SCENARIOS, ids=lambda x: getattr(x, "__name__", None) or str(x))
async def test_scenario_streaming(streaming, scenario, args):
    await scenario(*args)


async def test_streaming_session_uses_the_stream_not_requests(streaming):
    h = await Harness().start()
    await h.feed(quiet(200) + speech(300) + quiet(1000))
    user = await h.wait_for("user")
    assert user["text"] == Q
    await h.wait_for("turn_metrics")
    assert h.stt.calls == []  # no one-off request: the words came over the stream
    assert h.stt.sockets == 1 and h.stt.heard == [300]
    events = h.stt.events
    assert events.index("speech_start") < events.index("speech_end")
    assert h.tts.session_sentences == ["Ten thousand rupees."]  # the reply went over the call's TTS socket
    await h.close()
    assert h.stt.streams[0].closed


# ───────── 3. fallbacks ─────────

async def test_stream_without_a_final_falls_back_to_one_request(streaming):
    h = Harness()
    h.stt.silent = True  # the socket takes audio but never answers
    await h.start()
    await h.feed(quiet(200) + speech(300) + quiet(1000))
    user = await h.wait_for("user", timeout=5)
    assert user["text"] == Q and h.stt.calls == [300]  # the captured audio went by request instead
    await h.close()


async def test_refused_stream_falls_back_to_one_request(streaming):
    h = Harness()
    h.stt.refuse = True
    await h.start()
    await h.feed(quiet(200) + speech(300) + quiet(1000))
    user = await h.wait_for("user", timeout=5)
    assert user["text"] == Q and h.stt.calls
    await h.close()


async def test_broken_tts_socket_falls_back_to_requests(streaming):
    h = Harness()
    h.tts.broken = True
    await h.start()
    await h.feed(quiet(200) + speech(300) + quiet(1000))
    await h.wait_for("turn_metrics")
    assert h.tts.spoken == ["Ten thousand rupees."] and h.tts.session_sentences == []
    assert len(h.tts.failures) == 1  # counted like a failed request (out of credit -> backup for good)
    await h.close()


async def test_session_without_stream_support_is_unchanged():
    h = await Harness(brain=StubBrain()).start()
    assert h.session._stream is None and h.session._tts_live is None
    await h.feed(quiet(200) + speech(300) + quiet(1000))
    assert (await h.wait_for("user"))["text"] == SCRIPT[300][0]
    await h.close()
