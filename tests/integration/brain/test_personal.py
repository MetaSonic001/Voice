"""MVP 2: caller verification (registered mobile + one-time code) and answers from the caller's own data."""

import json
import re


ANJALI = "7107420369"  # dummy data: two Digital accounts (0001, 0002), FD, loan, cards


def _code(reply: dict) -> str:
    return re.search(r"\b(\d{6})\b", reply["auth"]["simulated_sms"]).group(1)


def _session(client, caller=ANJALI):
    return client.post("/api/v1/sessions", json={"caller_number": caller}).json()["id"]


def test_code_is_required_then_waiting_question_is_answered(client, container):
    sid = _session(client)
    first = client.post("/api/v1/ask", json={"question": "What is my balance in both accounts?", "session_id": sid}).json()
    assert first["outcome"] == "auth_required" and first["auth"]["masked_mobile"] == "******0369"
    assert "0369" in first["answer"] and "9,46,213" not in first["answer"]  # nothing disclosed before verification
    code = _code(first)

    wrong = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": "000000" if code != "000000" else "111111"}).json()
    assert wrong["auth"]["status"] == "invalid" and wrong["auth"]["attempts_left"] == 2

    ok = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()
    assert ok["auth"]["status"] == "verified"
    assert "₹9,46,213" in ok["reply"]["answer"] and "₹4,39,895" in ok["reply"]["answer"]

    # the code itself is never stored: not in traces, not in the audit trail, not in the session record
    with container.db.connection() as conn:
        stored = json.dumps([conn.execute("SELECT data, answer FROM traces WHERE session_id = %s", (sid,)).fetchall(),
                             conn.execute("SELECT detail FROM auth_events WHERE session_id = %s", (sid,)).fetchall(),
                             conn.execute("SELECT auth FROM sessions WHERE id = %s", (sid,)).fetchall()], default=str)
        events = [r["event"] for r in conn.execute("SELECT event FROM auth_events WHERE session_id = %s ORDER BY id",
                                                   (sid,)).fetchall()]
    assert code not in stored
    assert events[:3] == ["otp_sent", "otp_failed", "otp_verified"] and "data_read" in events


def test_three_wrong_codes_lock_verification(client):
    sid = _session(client)
    client.post("/api/v1/ask", json={"question": "my last transaction please", "session_id": sid})
    statuses = [client.post("/api/v1/auth/verify", json={"session_id": sid, "code": "123450"}).json()["auth"]["status"]
                for _ in range(4)]
    assert statuses == ["invalid", "invalid", "locked", "locked"]
    again = client.post("/api/v1/ask", json={"question": "my balance please", "session_id": sid}).json()
    assert again["outcome"] == "handoff" and again["auth"]["status"] == "locked"


def test_unknown_number_must_give_registered_mobile(client):
    sid = _session(client, "9000000001")
    asked = client.post("/api/v1/ask", json={"question": "What is my EMI?", "session_id": sid}).json()
    assert asked["auth"]["status"] == "need_mobile"
    bad = client.post("/api/v1/ask", json={"question": "it is 9123456780", "session_id": sid}).json()
    assert bad["auth"]["status"] == "not_registered"
    good = client.post("/api/v1/ask", json={"question": f"mera number +91 {ANJALI} hai", "session_id": sid}).json()
    assert good["auth"]["status"] == "otp_sent" and good["auth"]["masked_mobile"] == "******0369"


def test_numbered_transactions():
    from app.services.personal import _numbered
    assert _numbered(["On Monday, a.", "On Tuesday, b.", "On Friday, c."], "en") == \
        ["First, on Monday, a.", "Second, on Tuesday, b.", "Finally, on Friday, c."]
    assert _numbered(["On Monday, a.", "On Tuesday, b."], "en", last=False) == ["First, on Monday, a.", "Second, on Tuesday, b."]
    assert _numbered(["on Monday, a."], "en") == ["On Monday, a."]


def test_amounts_use_indian_grouping():
    from app.services.personal import money
    assert money(1234567) == "12,34,567" and money(52000.5) == "52,000.50"


def test_the_audit_names_what_was_disclosed_and_never_the_values(client, container):
    sid = _session(client)
    first = client.post("/api/v1/ask", json={"question": "What is my balance in both accounts?", "session_id": sid}).json()
    client.post("/api/v1/auth/verify", json={"session_id": sid, "code": _code(first)})
    with container.db.connection() as conn:
        read = conn.execute("SELECT detail FROM auth_events WHERE session_id = %s AND event = 'data_read'", (sid,)).fetchall()
    assert len(read) == 1 and "acct.balance" in read[0]["detail"]["fields"] and "9,46,213" not in json.dumps(read[0]["detail"])
