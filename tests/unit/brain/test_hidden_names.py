"""A name the PII check hid still finds the caller's own payment, and is never said (office D6 and D7, 24 Dec)."""

import pytest

from app.agent.checks import Checker
from app.agent.hidden import HiddenWords, hidden_words, payee_meant
from app.agent.slots import Slots

pytestmark = [pytest.mark.unit, pytest.mark.brain]

NAMES = ["Suresh Patel", "Myntra", "Rajesh Sharma", "Sharma Kirana Store", "Apollo Pharmacy"]


def test_only_the_words_that_were_hidden_are_kept_and_never_a_number():
    assert hidden_words("Did my payment to Suresh go through today?", "Did my payment to [NAME_1] go through today?") == ["suresh"]
    assert hidden_words("card 4111111111111111 for Suresh", "card [card] for [NAME_1]") == ["suresh"]
    assert hidden_words("What is the FD rate?", "What is the FD rate?") == []


@pytest.mark.parametrize("raw,masked", [
    ("my code is four five six seven eight nine", "my code is [number]"),  # our own rules masked it
    ("my otp is four five six", "my [secret]"),
    ("मेरा पिन चार पांच छह सात है", "मेरा [secret] है"),
    ("it is four five six seven", "it is [ACCOUNT_1]"),  # too short for our rules: only the PII model saw it
    ("it is forty five sixty", "it is [ACCOUNT_1]"),
    ("चार पांच छह सात", "[ACCOUNT_1]"),
    ("double four for Suresh", "[ACCOUNT_1] for [NAME_1]"),
    ("my pin, Suresh knows it", "my pin, [NAME_1] knows it")])
def test_a_spoken_code_is_never_kept_in_memory(raw, masked):
    h = HiddenWords()
    h.add("s1", raw, masked)
    assert hidden_words(raw, masked) == [] and h._calls == {}


@pytest.mark.parametrize("words,meant", [
    (["suresh"], "suresh patel"), (["myntra"], "myntra"),
    (["सुरेश"], "suresh patel"), (["मिंत्रा"], "myntra"), (["अपोलो"], "apollo pharmacy"),
    (["suresch"], "suresh patel"),  # a little room for speech-to-text spelling
    (["sharma"], "sharma"),  # two payees share it: both are found
    (["rajesh", "sharma"], "rajesh sharma"),
    (["suresh", "myntra"], ""),  # two different ones: never guessed
    (["vikram"], ""), ([], "")])
def test_the_hidden_words_name_one_of_the_callers_own_payees_or_nobody(words, meant):
    assert payee_meant(words, NAMES) == meant


def test_a_call_only_sees_its_own_hidden_words():
    from types import SimpleNamespace as N

    who = N(accounts=[N(transactions=[N(counterparty="Suresh Patel")])], credit_cards=[])
    h = HiddenWords()
    h.add("s1", "paid Suresh", "paid [NAME_1]")
    args = {"payee": "NAME_1", "when": "today"}
    assert h.with_payee("s1", args, who) == {"payee": "suresh patel", "when": "today"}
    assert args["payee"] == "NAME_1"  # what is logged stays hidden
    assert h.with_payee("s2", args, who) == h.with_payee("s1", args, None) == args
    assert h.with_payee("s1", {"payee": "Myntra"}, who) == {"payee": "Myntra"}


@pytest.mark.parametrize("said", ["Let me check today's payment to ADDRESS_1.", "Hello [NAME_1].", "I'll look for [name]."])
def test_a_hidden_value_is_never_said(said):
    c = Checker(Slots(), "payment to [ADDRESS_1] [NAME_1]")
    assert c.sentence(said) is None and c.dropped[0]["why"] == "hidden value"
    assert c.sentence("Let me check that payment.") == "Let me check that payment."


def test_hidden_words_go_when_the_call_ends_or_the_time_is_up(monkeypatch):
    h, now = HiddenWords(), [1000.0]
    monkeypatch.setattr("app.agent.hidden.time.monotonic", lambda: now[0])
    assert h.add("s1", "paid Suresh", "paid [NAME_1]") and h.add("s2", "paid Ramesh", "paid [NAME_1]")
    assert not h.add("s3", "hello", "hello")
    h.forget("s1")
    assert list(h._calls) == ["s2"]
    now[0] += 1800
    h.expire()  # the timer: nobody has to speak for this
    assert h._calls == {}
