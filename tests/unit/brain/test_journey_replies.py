"""Replies to a waiting question, read in code (services/journeys.py): no database, no LLM.

Both bugs are from office call b7f369eb (18 Dec 2026)."""

from types import SimpleNamespace

from app.services.confirm import read_reply
from app.services.flows import Engine
from app.services.journeys import Journeys, Step, pending
from app.services.open_questions import ordinal


def test_ordinals_pick_from_the_list_read_out():
    assert ordinal("पहली card.", 2) == 0  # feminine: "card" is feminine in Hindi
    assert ordinal("pehli wali", 2) == 0 and ordinal("pehle wala", 2) == 0
    assert ordinal("दूसरी वाली", 2) == 1 and ordinal("the second one", 2) == 1
    assert ordinal("the last one", 3) == 2 and ordinal("aakhri wala", 2) == 1
    assert ordinal("the third one", 2) is None  # only two were listed
    # not a pick: "before" / "last week" / two ordinals / digits
    for said in ("पहले मुझे balance बताइए", "maybe last week", "first ya second?", "6712 वाला।"):
        assert ordinal(said, 2) is None, said


def _journeys():
    return Journeys(None, SimpleNamespace(verified_customer=lambda sid: None), None, None, None, None)


def test_a_new_topic_while_the_fraud_team_is_offered_is_a_new_request():
    offer = pending("fraud_followup", "hi", what="", reason="lost card", ticket=None)
    for said in ("अच्छा, मुझे loan चाहिए, क्या आप दे सकते हो?", "ok, I need a loan, can you give me one?",
                 "what is my balance?", "accha mera FD kab mature hoga"):
        assert _journeys().resolve("s1", offer, said, "hi", "voice") is None, said  # answered as a new request


def test_a_question_about_the_fraud_keeps_the_offer():
    offer = pending("fraud_followup", "en", what="", reason="lost card", ticket=None)
    step = _journeys().resolve("s1", offer, "will I get the money back on my credit card?", "en", "voice")
    assert step is not None and step.outcome == "confirm" and step.pending == {**offer, "question": step.sentences[-1]}


# ───────── a card changes only on a clear yes to exactly that change (ADR 0042) ─────────

def _confirming(action="temp_block", kind="debit", changes=None, **extra):
    q = "Just to confirm, I'll temporarily block your debit card ending 7781. Shall I go ahead?"
    return pending("action", "en", question=q, then={}, **extra,
                   plan={"action": action, "kind": kind, "last4": "7781", "card_id": "c1", "variant": "", "changes": changes or {}})


def _card_journeys(monkeypatch):
    done = []
    monkeypatch.setattr(Journeys, "_do_action", lambda self, *a: done.append(1) or Step(["Done."], "action_done"))
    monkeypatch.setattr(Journeys, "start_handoff", lambda self, *a: Step(["Connecting you."], "handoff"))
    return _journeys(), done


def test_an_unclear_or_different_yes_never_changes_the_card(monkeypatch):
    journeys, done = _card_journeys(monkeypatch)
    for said in ("ok let me think", "sure after my payment clears", "yes unblock it", "yes the credit card",
                 "ok maybe tomorrow", "yes if there is no fee", "haan sochta hoon", "ठीक है, सोचता हूँ", "yes 6712"):
        p = _confirming()
        step = journeys.resolve("s1", p, said, "en", "voice")
        assert not done, said
        assert step is None or (step.sentences == [p["question"]] and step.pending["asked_again"]), said
        assert journeys.resolve("s1", _confirming(asked_again=True), said, "en", "voice") is None, said  # asked again only once
        assert not done, said


def test_a_clear_yes_changes_the_card(monkeypatch):
    for said in ("yes", "Yes, please.", "ok", "sure, go ahead", "go ahead", "yes block it", "please block it", "yes 7781",
                 "yes, block my debit card ending 7781", "yes I confirm", "haan kar do", "haan ji", "theek hai, kar dijiye",
                 "kar do", "हाँ", "जी हाँ, कर दीजिए।", "हाँ, ब्लॉक कर दो", "ठीक है", "okay thank you"):
        journeys, done = _card_journeys(monkeypatch)
        assert journeys.resolve("s1", _confirming(), said, "en", "voice").outcome == "action_done", said
        assert done == [1], said


def test_controls_need_a_yes_in_the_same_direction(monkeypatch):
    journeys, done = _card_journeys(monkeypatch)
    off = lambda: _confirming("controls", changes={"international": False})  # noqa: E731
    assert journeys.resolve("s1", off(), "yes turn it on", "en", "voice").outcome == "confirm" and not done
    assert journeys.resolve("s1", off(), "yes turn it off", "en", "voice").outcome == "action_done" and done


def test_asking_for_a_person_instead_of_confirming_leaves_the_card(monkeypatch):
    journeys, done = _card_journeys(monkeypatch)
    assert journeys.resolve("s1", _confirming(), "ok connect me to an agent", "en", "voice").outcome == "handoff"
    assert not done
    step = journeys.resolve("s1", _confirming(), "Yes, block it and connect me to someone.", "en", "voice")
    assert done and step.sentences == ["Done.", "Connecting you."]  # both were asked for: both happen


def test_the_hindi_full_stop_is_not_part_of_the_word():
    assert read_reply("हाँ।") == "yes" and read_reply("नहीं।") == "no"
    assert read_reply("ठीक है।", strict=True) == "yes"


def test_an_authored_journey_needs_the_same_clear_yes():
    flow = {"start": "ask", "steps": {
        "ask": {"id": "ask", "type": "ask", "expect": "yes_no", "confirms": "card_change", "retries": 0,
                "on": {"yes": "did", "no": "didnt", "unclear": "didnt"}},
        "did": {"id": "did", "type": "end", "outcome": "action_done"},
        "didnt": {"id": "didnt", "type": "end", "outcome": "cancelled"}}}
    engine = Engine(SimpleNamespace(flows={"block": flow}, release=0))
    for said, outcome in (("yes please", "action_done"), ("ok let me think", "cancelled"), ("yes the credit card", "cancelled")):
        run = {"journey": "block", "at": "ask", "consent": [], "tries": {}, "scope": {"p": {"plan": _confirming()["plan"]}}}
        assert engine.resume(run, said, SimpleNamespace(lang="en")).outcome == outcome, said
        assert run["consent"] == (["card_change"] if outcome == "action_done" else []), said
