"""Voice-safe text, and whole card conversations through the API (fake LLM, throwaway Postgres)."""

import re

from app.services.guard import risk_flags
from app.services.numbers import clean_markup, speech_text

RAVI = "9000000101"


def _ask(client, sid, text):
    return client.post("/api/v1/ask", json={"question": text, "session_id": sid}).json()


def _session(client, caller=RAVI):
    return client.post("/api/v1/sessions", json={"caller_number": caller}).json()["id"]


def test_markdown_never_reaches_the_voice_or_the_screen():
    assert clean_markup("- **Basic Savings (BSBDA)**: koi minimum balance nahi. [3]") == "Basic Savings (BSBDA): koi minimum balance nahi. [3]"
    assert clean_markup("Key benefits include: - 2 points per ₹100 [1].") == "Key benefits include: 2 points per ₹100 [1]."
    assert clean_markup("## Fees") == "Fees" and clean_markup("1. First, apply online.") == "First, apply online."
    # amounts, ranges, rates and account endings are left alone
    kept = "The fee is ₹4,999 + taxes, 23.88% p.a., ₹500 - ₹1,000, on account ending 4521."
    assert clean_markup(kept) == kept
    assert "*" not in speech_text("**Zenith+** costs ₹4,999 [1].", "en")


def test_otp_sharing_is_caught_in_three_languages():
    for said in ("maine apna OTP kisi ko bata diya", "I told him my OTP", "मैंने अपना ओटीपी किसी को बता दिया"):
        assert risk_flags(said) == ["otp_shared"], said
    assert risk_flags("what is an OTP") == []


def test_fraud_team_request_transfers_without_verification(client):
    reply = _ask(client, _session(client), "Please connect me to your fraud team")
    assert reply["outcome"] == "handoff" and "code" not in reply["answer"].lower()


def test_thanks_with_a_question_is_not_just_thanks():
    from app.services.smalltalk import is_courtesy

    assert is_courtesy("धन्यवाद") and is_courtesy("Thanks, that's all") and not is_courtesy("thanks, what is my balance?")


def test_blocked_card_unblock_then_carries_on_with_the_requested_setting(client, container):
    sid = _session(client, "9000000103")  # Arjun: debit card ending 5521 temporarily blocked, international off
    first = _ask(client, sid, "Please switch on international payments on my debit card")
    code = re.search(r"(\d{6})", first["auth"]["simulated_sms"]).group(1)
    reply = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    assert reply["outcome"] == "confirm" and "unblock" in reply["answer"]
    after = _ask(client, sid, "yes")  # unblocked, and the request is not forgotten: the next step is asked straight away
    assert after["outcome"] == "confirm" and "international" in after["answer"].lower() and "AU" in after["answer"]
    done = _ask(client, sid, "yes")
    assert done["outcome"] == "action_done"


def test_each_turn_records_the_bank_systems_it_called(client, container):
    sid = _session(client)
    first = _ask(client, sid, "What is my balance in both accounts?")
    code = re.search(r"(\d{6})", first["auth"]["simulated_sms"]).group(1)
    client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code})
    turns = client.get(f"/api/v1/calls/{sid}").json()["turns"]
    calls = [c for t in turns for c in t["bank_calls"]]
    systems = {c["system"] for c in calls}
    assert {"cif", "cbs"} <= systems and all(c["status"] == 200 for c in calls if c["system"] == "cbs")
    assert not any(re.search(r"\d{6,}", c["path"]) for c in calls)  # account numbers masked to the last 4 digits
