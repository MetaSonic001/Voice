"""Replies to a waiting question, read in code (services/journeys.py): no database, no LLM.

Both bugs are from office call b7f369eb (18 Dec 2026)."""

from types import SimpleNamespace

from app.services.journeys import Journeys, ordinal, pending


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
    assert step is not None and step.outcome == "confirm" and step.pending == offer
