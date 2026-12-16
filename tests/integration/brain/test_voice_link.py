"""The voice link: a call carried by the Pipecat service uses this brain exactly like the built-in engine.

The engine is played by the test: it sends the caller's words, keypad codes and audio; the brain streams checked
sentences back, verifies codes, gives fixed phrases, records the call and registers it for the agent desk.
"""

import json
import re

from app.services.live_calls import LIVE_SESSIONS

RAVI = "9000000101"


def _receive_until(ws, kind: str, turn_id: str | None = None) -> list[dict]:
    events = []
    while True:
        message = ws.receive()
        if message.get("bytes"):
            continue
        event = json.loads(message["text"])
        events.append(event)
        if event["type"] == kind and (turn_id is None or event.get("id") == turn_id):
            return events


def _start(ws, **extra) -> dict:
    ws.send_text(json.dumps({"type": "start", "language": "en", "engine": "test", **extra}))
    ready = json.loads(ws.receive_text())
    assert ready["type"] == "ready"
    return ready


def test_link_greets_and_gives_fixed_phrases(client):
    with client.websocket_connect("/api/v1/voice/link") as ws:
        ready = _start(ws)
        assert ready["session_id"] and ready["greeting"]["text"] and ready["sample_rate"] == 16000
        assert ready["session_id"] in LIVE_SESSIONS  # the desk can see the call
        ws.send_text(json.dumps({"type": "phrase", "kind": "reprompt", "language": "hi"}))
        phrase = json.loads(ws.receive_text())
        assert phrase["type"] == "phrase" and phrase["kind"] == "reprompt" and phrase["text"]
        ws.send_text(json.dumps({"type": "phrase", "kind": "not-a-phrase", "language": "en"}))
        ws.send_text(json.dumps({"type": "end", "reason": "test"}))
    assert ready["session_id"] not in LIVE_SESSIONS


def test_link_turn_streams_checked_sentences_and_keypad_code_verifies(client, container):
    with client.websocket_connect("/api/v1/voice/link") as ws:
        ready = _start(ws, caller_number=RAVI)
        sid = ready["session_id"]
        ws.send_bytes(bytes([1]) + bytes(3200))  # 100 ms of caller audio, for the recording
        ws.send_text(json.dumps({"type": "turn", "id": "t1", "text": "Show my last 5 transactions on account 4512",
                                 "timings": {"input": "speech"}}))
        events = _receive_until(ws, "turn_end", "t1")
        kinds = [e.get("kind") for e in events if e["type"] == "turn_event"]
        assert "auth" in kinds and kinds[-1] == "done"
        auth = next(e for e in events if e.get("kind") == "auth")["auth"]
        code = re.search(r"(\d{6})", auth["simulated_sms"]).group(1)
        ws.send_text(json.dumps({"type": "otp", "code": code}))
        verified = _receive_until(ws, "verified")[-1]
        assert verified["auth"]["status"] == "verified"
        pending = verified["pending_question"]
        assert pending and "4512" in pending  # the question that waited for the code is answered next
        ws.send_text(json.dumps({"type": "turn", "id": "t2", "text": pending, "timings": {"input": "after_verification"}}))
        events = _receive_until(ws, "turn_end", "t2")
        sentences = [e["text"] for e in events if e.get("kind") == "sentence"]
        assert sentences and "4512" in " ".join(sentences)
        done = next(e for e in events if e.get("kind") == "done")
        ws.send_text(json.dumps({"type": "voice_timings", "trace_id": done["trace_id"],
                                 "timings": {"voice_to_voice_ms": 1234}}))
        ws.send_text(json.dumps({"type": "event", "kind": "interrupted", "detail": {"while_saying": "x"}}))
        ws.send_text(json.dumps({"type": "end", "reason": "caller hung up"}))
    trace = client.get(f"/api/v1/traces/{done['trace_id']}").json()
    assert trace["data"]["voice"]["voice_to_voice_ms"] == 1234
    log = json.dumps(client.get(f"/api/v1/sessions/{sid}").json())
    assert code not in log  # the keypad code is never stored


def test_link_cancel_stops_a_turn(client):
    with client.websocket_connect("/api/v1/voice/link") as ws:
        _start(ws)
        ws.send_text(json.dumps({"type": "turn", "id": "t1", "text": "What is the minimum balance for a savings account?"}))
        ws.send_text(json.dumps({"type": "cancel", "id": "t1"}))
        events = _receive_until(ws, "turn_end", "t1")
        assert events[-1]["type"] == "turn_end"
        ws.send_text(json.dumps({"type": "end"}))


def test_desk_can_join_and_end_a_linked_call(client, container):
    with client.websocket_connect("/api/v1/voice/link") as ws:
        ready = _start(ws, caller_number=RAVI)
        call = LIVE_SESSIONS[ready["session_id"]]
        ws.send_text(json.dumps({"type": "turn", "id": "t1", "text": "Please connect me to your fraud team"}))
        events = _receive_until(ws, "turn_end", "t1")
        handoff = next(e for e in events if e.get("kind") == "handoff")["handoff"]
        assert handoff["id"] and call.handoff and call.mode == "hold"
        with client.websocket_connect(f"/api/v1/desk/stream?handoff_id={handoff['id']}&agent=Asha") as desk:
            joined = _receive_until(ws, "agent_joined")[-1]
            assert joined["agent"] == "Asha"
            assert json.loads(desk.receive_text())["type"] == "ready"
            ws.send_bytes(bytes([1]) + b"\x01\x00" * 320)  # the caller speaks: bridged to the person
            assert desk.receive_bytes() == b"\x01\x00" * 320
            desk.send_bytes(b"\x02\x00" * 320)  # the person speaks: sent to the engine to play
            while True:
                message = ws.receive()
                if message.get("bytes"):
                    assert message["bytes"][0] == 3 and message["bytes"][1:] == b"\x02\x00" * 320
                    break
        closed = _receive_until(ws, "close")[-1]
        assert closed["type"] == "close"
