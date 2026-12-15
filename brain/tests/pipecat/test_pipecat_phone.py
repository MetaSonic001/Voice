"""Phone calls through the media gateway (phone.py): the webhook, the caller's number, the line limit, log privacy.

Offline: no LiveKit server. The call itself (joining the room) is replaced by a stub; what is tested is everything
this service decides before and around it.
"""

import asyncio
import base64
import hashlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.protobuf.json_format import MessageToJson
from livekit import api

from pipecat_agent import logs, phone
from pipecat_agent.config import load

KEY, SECRET = "testkey", "a-test-secret-that-is-long-enough-1234"


def _event(kind=api.ParticipantInfo.Kind.SIP, event="participant_joined", room="call-1800_abc", number="+919000000101"):
    return MessageToJson(api.WebhookEvent(
        event=event, room=api.Room(name=room),
        participant=api.ParticipantInfo(identity="sip_caller", kind=kind, attributes={"sip.phoneNumber": number})))


def _signed(body: str, secret: str = SECRET) -> str:
    digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
    return api.AccessToken(KEY, secret).with_sha256(digest).to_jwt()


@pytest.fixture
def service(monkeypatch):
    started, hung_up, calls, tasks = [], [], {}, set()

    async def fake_call(s, room, caller, calls_, modes):
        started.append((room, caller))

    async def fake_hang_up(s, room):
        hung_up.append(room)

    monkeypatch.setattr(phone, "_phone_call", fake_call)
    monkeypatch.setattr(phone, "hang_up", fake_hang_up)
    s = load(livekit_url="ws://gateway:7880", livekit_api_key=KEY, livekit_api_secret=SECRET, max_live_calls=2)
    app = FastAPI()
    app.include_router(phone.make_router(calls, tasks, s, lambda s: {}))
    with TestClient(app) as client:
        yield client, started, hung_up, calls


def _post(client, body, auth):
    r = client.post("/livekit/webhook", content=body, headers={"authorization": auth,
                                                                        "content-type": "application/webhook+json"})
    return r


def test_a_phone_caller_starts_a_call_with_their_number(service):
    client, started, _, _ = service
    body = _event()
    r = _post(client, body, _signed(body))
    assert r.status_code == 200 and r.json()["status"] == "answering"
    assert started == [("call-1800_abc", "9000000101")]


def test_unsigned_or_tampered_webhooks_are_refused(service):
    client, started, _, _ = service
    body = _event()
    assert _post(client, body, "").status_code == 401
    assert _post(client, body, _signed(body, secret="another-secret-that-is-long-enough-123")).status_code == 401
    assert _post(client, body.replace("9000000101", "9000000105"), _signed(body)).status_code == 401  # body changed
    assert started == []


def test_only_a_sip_caller_joining_starts_a_call(service):
    client, started, _, _ = service
    for body in (_event(kind=api.ParticipantInfo.Kind.STANDARD), _event(event="room_started"),
                 _event(event="participant_left"), _event(room="tester-ab12")):  # last: an outbound SIP leg
        assert _post(client, body, _signed(body)).json()["status"] == "ignored"
    assert started == []


def test_one_call_per_room_and_the_line_limit(service):
    client, started, hung_up, calls = service
    calls["call-busy-1"] = {}
    body = _event()
    assert _post(client, body, _signed(body)).json()["status"] == "answering"
    assert _post(client, body, _signed(body)).json()["status"] == "already answering"  # a retried webhook
    other = _event(room="call-1800_xyz")
    assert _post(client, other, _signed(other)).json()["status"] == "busy"  # 2 lines in use (MAX_LIVE_CALLS=2)
    assert started == [("call-1800_abc", "9000000101")]
    assert hung_up == ["call-1800_xyz"]  # refused calls are hung up, not left in silence


@pytest.mark.parametrize("kw", [{"livekit_url": ""}, {"livekit_url": "ws://gateway:7880", "livekit_api_secret": ""}])
def test_off_without_a_gateway_or_its_keys(kw):
    s = load(**{"livekit_url": "ws://gateway:7880", "livekit_api_key": KEY, "livekit_api_secret": SECRET, **kw})
    assert not phone.enabled(s)
    app = FastAPI()
    app.include_router(phone.make_router({}, set(), s, lambda s: {}))
    with TestClient(app) as client:
        assert client.post("/livekit/webhook", content="{}").status_code == 404


@pytest.mark.parametrize("raw,expected", [("+919000000101", "9000000101"), ("09000000101", "9000000101"),
                                          ("9000000101", "9000000101"), ("sip:+91 90000 00101", "9000000101"),
                                          ("", None), ("anonymous", None), ("12345", None)])
def test_caller_number_as_the_bank_stores_it(raw, expected):
    assert phone.caller_number({"sip.phoneNumber": raw}) == expected


def test_the_agent_token_admits_one_room_only():
    s = load(livekit_api_key=KEY, livekit_api_secret=SECRET)
    claims = api.TokenVerifier(KEY, SECRET).verify(phone.agent_token(s, "call-1800_abc"))
    assert claims.identity == phone.AGENT_IDENTITY
    assert claims.video.room == "call-1800_abc" and claims.video.room_join
    assert not claims.video.room_admin and not claims.video.room_create


def test_keypad_tone_lines_never_reach_the_log():
    assert not logs.keep({"message": "LiveKitTransport DTMF event: {'tone': '4', 'digit': '4'}"})
    assert not logs.keep({"message": "SIP dtmf event: 7"})
    assert logs.keep({"message": "Participant connected: sip_caller"})


def test_http_url_for_the_room_service():
    assert phone.http_url("ws://gateway:7880") == "http://gateway:7880"
    assert phone.http_url("wss://gw.example:443") == "https://gw.example:443"


def test_hang_up_never_raises(monkeypatch):
    class Boom:
        def __init__(self, *a, **k):
            raise RuntimeError("no gateway")

    monkeypatch.setattr(phone.api, "LiveKitAPI", Boom)
    asyncio.run(phone.hang_up(load(livekit_url="ws://nowhere:7880"), "call-x"))


def test_the_call_pipeline_builds_on_the_livekit_transport():
    """The phone call runs the same pipeline as a browser call; only the transport differs (no server needed to
    build it: the transport connects when the pipeline starts)."""
    from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport

    from pipecat_agent.mixer import CallMixer
    from pipecat_agent.pipeline import build, make_filter
    from pipecat_agent.testing import FakeLink

    async def go():
        s = load(livekit_url="ws://gateway:7880", livekit_api_key=KEY, livekit_api_secret=SECRET, noise_filter="none")
        link = FakeLink()
        ready = await link.start(caller_number="9000000101", language="hi")
        mixer = CallMixer(on_played=link.agent_audio, music_rate=s.audio_rate)
        transport = LiveKitTransport(s.livekit_url, phone.agent_token(s, "call-1"), "call-1", LiveKitParams(
            audio_in_enabled=True, audio_out_enabled=True, audio_in_sample_rate=s.audio_rate,
            audio_out_sample_rate=s.audio_rate, audio_in_filter=make_filter(s), audio_out_mixer=mixer,
            audio_in_user_tracks=False))
        worker, turn_taker = build(transport, s, link, ready, mixer)
        assert worker is not None and turn_taker is not None

    asyncio.run(go())


def test_a_phone_call_runs_the_voice_core_at_16_khz(monkeypatch):
    """The voice core stays at 16 kHz PCM16 for phone calls too. The 8 kHz G.711 leg ends at the gateway: LiveKit SIP
    turns G.711 into the room's audio and back, and the LiveKit SDK hands Pipecat 16 kHz. If someone sets the phone
    transport, the mixer, STT, TTS or VAD to another rate, this fails, so nothing is ever converted twice."""
    from pipecat_agent import pipeline
    from pipecat_agent.testing import FakeLink

    seen: dict = {}

    class StopHere(Exception):
        pass

    def fake_transport(url, token, room, params):  # record what the call asks LiveKit for, then stop the call
        seen["params"] = params
        raise StopHere

    async def no_hang_up(s, room):
        seen["hung_up"] = room

    monkeypatch.setattr(phone, "BrainLink", lambda url: FakeLink())
    monkeypatch.setattr(phone, "LiveKitTransport", fake_transport)
    monkeypatch.setattr(phone, "hang_up", no_hang_up)
    s = load(livekit_url="ws://gateway:7880", livekit_api_key=KEY, livekit_api_secret=SECRET, sarvam_api_key="x")
    assert s.audio_rate == 16000
    calls = {"call-1": {}}
    asyncio.run(phone._phone_call(s, "call-1", "9000000101", calls, lambda s: {}))
    p = seen["params"]
    assert (p.audio_in_sample_rate, p.audio_out_sample_rate, p.audio_out_mixer.rate) == (16000, 16000, 16000)
    assert seen["hung_up"] == "call-1" and "call-1" not in calls  # a failed set-up still frees the line
    for part in (pipeline.make_stt(s), pipeline.make_tts(s), pipeline.make_vad(s)):
        assert part._init_sample_rate == 16000, type(part).__name__
