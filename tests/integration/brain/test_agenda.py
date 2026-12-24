"""The call agenda: several questions in one turn, answered one at a time, nothing lost.

Pure rules first (services/agenda.py, no database), then the versioned state save, and whole conversations through the
API with the fake LLM.
"""

import re

from app.services import agenda
from app.services.review import build_packet, code_checks
from app.services.state import CallState, merge

RAVI = "9000000101"


# ───────── the rules, in code ─────────

def _asked(*labels: str) -> CallState:
    s = CallState()
    agenda.add(s, [{"label": f"your {x}", "quote": f"tell me my {x}"} for x in labels])
    return s


def test_offers_take_the_newest_turn_first_then_go_back_and_let_go_after_two():
    s = _asked("transactions", "loan")
    offer = agenda.next_offer(s)
    assert agenda.offer_text(s, offer, "en") == "Shall I go on to your transactions?"
    assert agenda.offer_pending(offer, "x") == {"item": offer["id"], "text": "x"}
    agenda.add(s, [])  # a new question in the middle: the offer now says "go back"
    assert agenda.offer_text(s, agenda.next_offer(s), "en") == "Shall I go back to your transactions?"
    agenda.offer_pending(offer, "x")  # offered twice, never taken up
    assert agenda.label(agenda.next_offer(s), "en") == "your loan" and agenda.find(s, offer["id"])["status"] == "dropped"


def test_stop_and_hand_over_settle_everything_left():
    s = _asked("transactions", "loan")
    assert agenda.unresolved(s) == ["your transactions", "your loan"]
    agenda.stop(s)
    assert {i["status"] for i in s.agenda} == {"skipped"} and agenda.unresolved(s) == []
    s = _asked("transactions")
    agenda.hand_over(s)
    assert s.agenda[0]["status"] == "handed_over" and agenda.next_offer(s) is None


def test_the_agenda_stays_small_however_long_the_call():
    s = CallState()
    for n in range(40):
        agenda.add(s, [{"label": "", "quote": f"question {n}"}])
        agenda.stop(s)
    assert len(s.agenda) == agenda.MAX_KEPT and s.agenda[-1]["quote"] == "question 39"


def test_money_deducted_in_passing_is_asked_about_once():
    s = CallState()
    agenda.add(s, [], unrecognised_debit=True)
    agenda.add(s, [], unrecognised_debit=True)
    assert len(s.agenda) == 1
    for lang, words in (("en", "don't recognise"), ("hi", "पेमेंट"), ("hinglish", "payment")):
        assert words in agenda.offer_text(s, s.agenda[0], lang)


# ───────── the versioned save ─────────

def test_two_turns_saving_at_once_keep_both_turns_work(client, container):
    sid = client.post("/api/v1/sessions", json={"caller_number": RAVI}).json()["id"]
    store = container.conversation.states
    a, b = store.load(sid), store.load(sid)
    agenda.add(a, [{"label": "your balance", "quote": "balance"}])
    assert store.save(sid, a) and a.v == 1
    agenda.add(b, [{"label": "FD rates", "quote": "fd rate"}])  # b read version 0: its save clashes, is merged, then saved
    b.agenda[-1].update(id=2, status="done")
    assert store.save(sid, b) and b.v == 2
    saved = store.load(sid)
    assert [(i["id"], i["status"]) for i in saved.agenda] == [(1, "pending"), (2, "done")] and saved.v == 2
    late = CallState(agenda=[{**saved.agenda[0], "status": "pending"}], v=0)
    settled = CallState(agenda=[{**saved.agenda[0], "status": "done"}], v=5)
    assert merge(late, settled).agenda[0]["status"] == "done" and late.v == 5  # a settled item is never reopened


def test_review_flags_a_question_left_unanswered():
    call = {"turns": [], "events": [], "alerts": [], "auth_events": [],
            "agenda": [{"label": "your FD", "status": "pending"}, {"label": "your loan", "status": "skipped"}]}
    check = next(c for c in code_checks(call, build_packet(call)) if c.name == "every_request_answered")
    assert not check.ok and check.detail.endswith("your FD")


# ───────── whole conversations (fake LLM) ─────────

def _ask(client, sid, text):
    return client.post("/api/v1/ask", json={"question": text, "session_id": sid}).json()


def _verified(client, question):
    sid = client.post("/api/v1/sessions", json={"caller_number": RAVI}).json()["id"]
    first = _ask(client, sid, question)
    assert first["outcome"] == "auth_required"
    code = re.search(r"(\d{6})", first["auth"]["simulated_sms"]).group(1)
    return sid, client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]


def test_verification_in_the_middle_keeps_both_requests(client, container):
    """Smoke A3 (17 Nov): the second request was lost when the text was read again after the code."""
    sid, reply = _verified(client, "block my credit card ending 6712 temporarily and then what is my balance in both accounts")
    assert reply["outcome"] == "confirm" and "6712" in reply["answer"]
    assert [i["status"] for i in container.conversation.states.load(sid).agenda] == ["pending"]
    declined = _ask(client, sid, "no")
    assert "Shall I go on to" in declined["answer"] and "balance" in declined["answer"]
    assert "4521" in _ask(client, sid, "yes")["answer"]


THREE = "what is my balance in both accounts and then show my last 5 transactions in both accounts and then when is my next emi"


def test_three_questions_are_answered_one_by_one_and_the_caller_can_stop(client, container):
    sid, _ = _verified(client, "what is my balance in both accounts")
    first = _ask(client, sid, THREE)
    assert "4521" in first["answer"] and "Shall I go on to" in first["answer"] and "transactions" in first["answer"]
    second = _ask(client, sid, "yes")
    assert "₹" in second["answer"] and "emi" in second["answer"].lower()  # the next one is offered after it
    stopped = _ask(client, sid, "no")
    assert "leave" in stopped["answer"]
    assert [i["status"] for i in container.conversation.states.load(sid).agenda][-2:] == ["done", "skipped"]


def test_goodbye_with_questions_left_gets_one_reminder(client, container):
    sid, _ = _verified(client, "what is my balance in both accounts")
    _ask(client, sid, THREE)
    container.conversation.traces.set_pending(sid, None)  # the offer was left unanswered and has gone
    reminder = _ask(client, sid, "ok bye")
    assert reminder["answer"].startswith("Before you go, you'd also asked about")
    done = _ask(client, sid, "no, bye")
    assert "Thank you for calling" in done["answer"]
    assert "pending" not in {i["status"] for i in container.conversation.states.load(sid).agenda}
