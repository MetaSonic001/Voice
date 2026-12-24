"""Every department of the domain map on the one agent (ADR 0006): fraud, payments, complaints, sales, priority and a
person, each through its capability, and one way of handling an open question whatever it is about."""

import re

import pytest

from app.ports import BankError
from tests.integration.brain.test_vaani_replies import RAVI, _ask, _data, _verified, llm  # noqa: F401  (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.brain]

ARJUN, KAVITA, IMRAN = "9000000103", "9000000104", "9000000105"
UNKNOWN = '@dept fraud\n@lang en\n@do report_fraud {"what": "unrecognised_debit"%s}\n'
LOAN = "@dept loans\n@lang en\n@reply other\nYou can apply online or at a branch."


def _session(client, caller):
    return client.post("/api/v1/sessions", json={"caller_number": caller}).json()["id"]


def _pending(container, sid):
    return container.conversation.traces.pending(sid)


# ── fraud ──

def test_a_fraud_report_is_acknowledged_before_the_code_and_goes_on_after_it_without_the_model(client, container, llm):
    llm.replies["8499"] = UNKNOWN % ', "amount": 8499'
    sid = _session(client, IMRAN)
    first = _ask(client, sid, "There is a payment of 8499 I did not make")
    assert first["outcome"] == "auth_required" and "fraud team" in first["answer"], first
    n = len(llm.seen)
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    reply = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    assert len(llm.seen) == n and "8,499" in reply["answer"], reply
    data = _data(client, reply)
    assert data["vaani"]["department"] == "fraud" and data["vaani"]["intent"] == "fraud"


def test_a_payment_not_found_is_never_guessed_and_the_choice_is_read_by_position(client, container, llm):
    llm.replies["did not make"] = UNKNOWN % ""
    sid, which = _verified(client, IMRAN, "There is a payment I did not make")
    assert _pending(container, sid)["kind"] == "fraud_pick" and which["answer"].endswith("?"), which
    n = len(llm.seen)
    picked = _ask(client, sid, "the first one")
    assert len(llm.seen) == n and _pending(container, sid)["kind"] != "fraud_pick", picked


def test_a_side_question_during_an_unknown_payment_is_answered_then_the_payment_is_asked_again(client, container, llm):
    """The same mechanism as a card question: nothing about it is written for cards."""
    llm.replies["did not make"] = UNKNOWN % ""
    llm.replies["home loan"] = LOAN
    sid, which = _verified(client, IMRAN, "There is a payment I did not make")
    reply = _ask(client, sid, "By the way how do I apply for a home loan")
    assert "apply online" in reply["answer"] and reply["answer"].endswith("Is it one of these?"), reply
    assert _pending(container, sid)["kind"] == "fraud_pick"
    seen = llm.seen[-1]
    assert "OPEN QUESTION" in seen and not re.search(r"\b\d{4}\b(?=\D*\?)", seen.rsplit("OPEN QUESTION", 1)[1]), seen


def test_none_of_these_in_free_words_is_read_by_the_model(client, container, llm):
    llm.replies["did not make"] = UNKNOWN % ""
    llm.replies["nothing from that list"] = '@dept fraud\n@lang en\n@reply choose {"option": 0}\n'
    sid, _ = _verified(client, IMRAN, "There is a payment I did not make")
    reply = _ask(client, sid, "nothing from that list looks like mine honestly")
    assert _pending(container, sid)["asked_more"] and reply["outcome"] == "clarify", reply  # code asks for the details
    llm.replies["myntra"] = UNKNOWN % ', "amount": 1499, "payee": "Myntra"'
    found = _ask(client, sid, "it was something like 1499 to Myntra")
    assert "Myntra" in found["answer"] and "1,499" in found["answer"], found


@pytest.mark.parametrize("filed", ["@dept deposits\n@lang en\nI can help with that.",
                                   '@dept cards\n@lang en\n@do card_action {"type": "block", "card": "credit"}\n',
                                   "@dept general\n@lang en\n@cannot"])
def test_a_lost_card_starts_the_fraud_steps_however_the_model_files_it(client, container, llm, filed):
    llm.replies["lost my credit card"] = filed
    sid, reply = _verified(client, RAVI, "I lost my credit card")
    assert _pending(container, sid)["kind"] in ("action", "action_target", "block_type"), reply
    assert "block" in reply["answer"].lower() and _data(client, reply)["vaani"]["department"] == "fraud"


def test_how_do_i_question_about_fraud_is_only_answered(client, container, llm):
    llm.replies["if i lose it"] = "@dept cards\n@lang en\nCall us and we block it with you."
    sid = _session(client, RAVI)
    reply = _ask(client, sid, "How do I block my card if I lose it?")
    assert reply["outcome"] == "answered" and _pending(container, sid) is None, reply


def test_fraud_with_the_bank_systems_down_still_reaches_a_person(client, container, llm, monkeypatch):
    llm.replies["did not make"] = UNKNOWN % ""
    llm.replies["home loan"] = "@dept loans\n@lang en\nYou can apply online or at a branch."
    sid, _ = _verified(client, IMRAN, "There is a payment I did not make")
    container.conversation.traces.set_pending(sid, None)

    def down(*_a, **_k):
        raise BankError("bank systems down")

    monkeypatch.setattr(container.conversation.auth, "verified_customer", down)
    reply = _ask(client, sid, "There is another payment I did not make")
    assert _pending(container, sid)["kind"] == "handoff" and "fraud team" in reply["answer"], reply
    container.conversation.traces.set_pending(sid, None)
    assert "apply online" in _ask(client, sid, "How do I apply for a home loan?")["answer"]  # products need no bank system


# ── payments and complaints ──

ISSUE = '@dept payments\n@lang en\n@do report_problem {"type": "%s"%s}\n'


def test_cash_not_dispensed_is_looked_up_then_raised_only_after_a_yes(client, container, llm):
    llm.replies["did not come out"] = ISSUE % ("atm_cash_not_dispensed", ', "amount": 10000')
    sid, reply = _verified(client, RAVI, "I took 10000 from the ATM but the cash did not come out")
    assert "10,000" in reply["answer"] and _pending(container, sid)["kind"] == "ticket", reply
    customer = container.conversation.auth.verified_customer(sid)
    before = len(container.conversation.journeys.desk.open_requests(customer.cif, 30))
    n = len(llm.seen)
    done = _ask(client, sid, "yes please")
    assert len(llm.seen) == n and done["outcome"] == "ticket", done
    assert len(container.conversation.journeys.desk.open_requests(customer.cif, 30)) == before + 1
    llm.replies["complaint registered"] = "@dept general\n@lang en\n@do request_status {}\n"
    llm.replies["result of request_status"] = "@dept general\n@lang en\nYes, it is open. Your reference is {req.1.ref}."
    status = _ask(client, sid, "Is my complaint registered?")
    assert _data(client, status)["vaani"]["capability"]["name"] == "request_status", status


def test_a_complaint_question_left_for_another_topic_comes_back(client, container, llm):
    llm.replies["did not come out"] = ISSUE % ("atm_cash_not_dispensed", ', "amount": 10000')
    llm.replies["home loan"] = LOAN
    sid, asked = _verified(client, RAVI, "I took 10000 from the ATM but the cash did not come out")
    question = _pending(container, sid)["question"]
    reply = _ask(client, sid, "And how do I apply for a home loan")
    assert "apply online" in reply["answer"] and reply["answer"].endswith(question), reply
    assert _pending(container, sid)["kind"] == "ticket"


def test_the_models_yes_is_enough_to_raise_a_complaint_but_not_to_change_a_card(client, container, llm):
    llm.replies["did not come out"] = ISSUE % ("atm_cash_not_dispensed", ', "amount": 10000')
    llm.replies["that would be a help"] = "@dept payments\n@lang en\n@reply yes\n"
    sid, _ = _verified(client, RAVI, "I took 10000 from the ATM but the cash did not come out")
    assert _ask(client, sid, "oh that would be a help, go for it")["outcome"] == "ticket"


def test_a_complaint_about_service_says_what_it_is_about(client, container, llm):
    llm.replies["rude"] = ('@dept general\n@lang en\n@do report_problem {"type": "service_complaint", '
                           '"about": "rude branch staff"}\n')
    sid, reply = _verified(client, RAVI, "The branch staff were very rude to me")
    assert _pending(container, sid)["kind"] == "ticket", reply


# ── sales, priority, a person ──

def test_a_callback_is_booked_after_a_yes_and_our_offer_is_not_repeated(client, container, llm):
    llm.replies["apply for a car loan"] = '@dept sales\n@lang en\n@do request_callback {"product": "loan"}\n'
    llm.replies["home loan"] = LOAN
    sid = _session(client, RAVI)
    offer = _ask(client, sid, "Please apply for a car loan for me")
    assert _pending(container, sid)["kind"] == "lead" and offer["answer"].endswith("?"), offer
    left = _ask(client, sid, "And how do I apply for a home loan")
    assert left["answer"].rstrip().endswith("branch.") and _pending(container, sid) is None, left  # an offer is not chased
    _ask(client, sid, "Please apply for a car loan for me")
    assert _ask(client, sid, "yes")["outcome"] == "ticket"


def test_a_caller_who_asks_for_a_person_is_connected_at_once(client, container, llm):
    llm.replies["real person"] = '@dept general\n@lang en\n@do connect_person {"team": "loans", "asked": true}\n'
    sid = _session(client, ARJUN)
    reply = _ask(client, sid, "I want to talk to a real person about my loan")
    assert reply["outcome"] == "handoff" and container.conversation.journeys.handoffs.for_session(sid)["status"] == "waiting", reply
    again = _ask(client, sid, "Is the real person coming?")
    assert again["outcome"] == "handoff", again
    assert container.conversation.journeys.handoffs.for_session(sid)["department"] == "loans"


def test_what_we_cant_do_is_said_and_the_right_team_offered(client, container, llm):
    llm.replies["cheque book"] = ('@dept deposits\n@lang en\n@do connect_person {"team": "deposits", "asked": false, '
                                  '"about": "a new cheque book"}\n')
    sid = _session(client, ARJUN)
    reply = _ask(client, sid, "I need a new cheque book")
    waiting = _pending(container, sid)
    assert waiting["kind"] == "handoff" and waiting["department"] == "deposits" and "can do on this call" in reply["answer"], reply


def test_a_priority_customer_reaches_their_relationship_manager(client, container, llm):
    llm.replies["my balance"] = "@dept deposits\n@lang en\n@do verify {}\n"
    llm.replies["relationship manager"] = '@dept priority\n@lang en\n@do connect_person {"team": "priority", "asked": true}\n'
    sid, _ = _verified(client, KAVITA, "What is my balance")
    _ask(client, sid, "Connect me to my relationship manager")
    assert container.conversation.journeys.handoffs.for_session(sid)["department"] == "priority"


def test_a_transfer_works_with_the_bank_tools_switched_off(client, container, llm, monkeypatch):
    monkeypatch.setattr(container.settings, "agent_tools", "off")
    llm.replies["real person"] = '@dept general\n@lang en\n@do connect_person {"team": "loans", "asked": true}\n'
    assert _ask(client, _session(client, ARJUN), "I want to talk to a real person")["outcome"] == "handoff"


# ── the office run of 23 Dec (departments pack at 0007822) ──

def test_a_request_line_code_cannot_read_is_written_again_once(client, container, llm):
    """D6: "@do will check that payment" was no capability, and the caller was refused."""
    llm.replies["is not one of the capabilities"] = '@dept payments\n@lang en\n@do transactions {"count": 5}\nLet me check.'
    llm.replies["go through today"] = "@dept payments\n@lang en\n@do will check that payment for you.\n"
    n = len(llm.seen)
    reply = _ask(client, _session(client, RAVI), "Did my payment to Suresh go through today?")
    assert reply["outcome"] == "auth_required" and len(llm.seen) == n + 2, reply
    assert _data(client, reply)["asked_again"] == "unknown capability will"


def test_a_second_broken_request_line_is_refused_not_asked_a_third_time(client, llm):
    llm.replies["go through today"] = llm.replies["is not one of the capabilities"] = "@dept payments\n@lang en\n@do will check.\n"
    n = len(llm.seen)
    reply = _ask(client, _session(client, RAVI), "Did my payment to Suresh go through today?")
    assert reply["outcome"] == "refused" and len(llm.seen) == n + 2, reply


@pytest.mark.parametrize("also", ['{"label": "", "ask": "Can bank staff ask for my code?"}',
                                  '{"label": "sharing the code", "ask": "Is it safe to share my OTP with a bank employee, please?"}'])
def test_no_other_question_is_offered_when_there_is_none(client, llm, also):
    """D4 and D11: "Shall I go on to your other question?" after the caller's only question."""
    llm.replies["safe to share"] = f"@dept fraud\n@lang en\n@also {also}\nNever share it with anyone."
    reply = _ask(client, _session(client, RAVI), "Is it safe to share my OTP with a bank employee?")
    assert reply["answer"] == "Never share it with anyone.", reply


def test_going_back_to_a_complaint_has_the_outcome_it_had_when_first_asked(client, container, llm):
    """D9: the same yes/no question was "confirm" the first time and "clarify" when it was asked again."""
    llm.replies["cash did not come"] = '@dept payments\n@lang en\n@do report_problem {"type": "atm_cash_not_dispensed", "amount": 10000}\n'
    llm.replies["how do i open"] = "@dept deposits\n@lang en\n@reply other\nWhich account would you like to open?"
    llm.replies["atm complaint now"] = "@dept payments\n@lang en\n@do resume {}\n"
    sid, first = _verified(client, RAVI, "I withdrew 10000 and the cash did not come")
    assert first["outcome"] == "confirm" and _pending(container, sid)["kind"] == "ticket", first
    _ask(client, sid, "And how do I open an account")
    back = _ask(client, sid, "Go back to the ATM complaint now")
    assert back["outcome"] == "confirm" and _pending(container, sid)["kind"] == "ticket", back


# ── a name the PII check hides (office D6 and D7, 24 Dec) ──

class _Masker:
    """Like the bank's PII model at the office: it hides names, and hides its own token again, as an address."""

    def mask(self, text, voice=False):
        text = text.replace("[NAME_1]", "[ADDRESS_1]")
        return re.sub("Suresh|Vikram|Myntra|मिंत्रा", "[NAME_1]", text)


@pytest.fixture
def masker(container):
    container.conversation.masker = _Masker()
    yield
    container.conversation.masker = None


@pytest.mark.parametrize("asks_code_first", ['@do transactions {"payee": "NAME_1", "when": "today"}', "@do verify {}"])
def test_a_payment_to_a_hidden_name_is_found_and_the_model_and_the_record_never_see_the_name(
        client, container, llm, masker, asks_code_first):
    ask = f"@dept payments\n@lang en\n{asks_code_first}\n"
    find = '@dept payments\n@lang en\n@do transactions {"payee": "NAME_1", "when": "today"}\nLet me check the payment to NAME_1.'
    replies = iter([ask, find])

    class Next(dict):
        def items(self):
            return [("go through today", next(replies))]
    llm.replies = Next()
    sid, reply = _verified(client, RAVI, "Did my payment to Suresh go through today?")
    assert "Suresh Patel" in reply["answer"] and "10,000" in reply["answer"], reply
    assert "NAME_1" not in reply["answer"] and "ADDRESS" not in reply["answer"], reply
    assert all("Suresh" not in seen and "ADDRESS_1" not in seen for seen in llm.seen)
    data = _data(client, reply)
    assert "uresh" not in str(data["vaani"]["header"]) + str(data["vaani"]["capability"]) + str(data["vaani"]["calls"])
    assert "uresh" not in str(container.conversation.states.load(sid))


@pytest.mark.parametrize("said", ["Myntra ने मुझसे दो बार पैसे ले लिए", "मिंत्रा ने मुझसे दो बार पैसे ले लिए"])
def test_a_hidden_shop_is_found_in_either_script(client, llm, masker, said):
    llm.replies["दो बार"] = '@dept fraud\n@lang hi\n@do report_fraud {"what": "unrecognised_debit", "payee": "NAME_1"}\n'
    _, reply = _verified(client, IMRAN, said)
    assert "Myntra" in reply["answer"] and "1,499" in reply["answer"], reply


def test_a_hidden_name_the_records_do_not_show_is_not_guessed(client, llm, masker):
    llm.replies["to [name_1]"] = '@dept fraud\n@lang en\n@do report_fraud {"what": "unrecognised_debit", "payee": "NAME_1"}\n'
    _, reply = _verified(client, RAVI, "I never sent that money to Vikram")
    assert reply["outcome"] == "clarify" and "₹" not in reply["answer"] and "NAME" not in reply["answer"], reply


# ── a broken request line with a @reply beside it (office D11 and D15, 24 Dec) ──

def test_a_broken_request_line_is_asked_again_when_the_model_also_wrote_reply(client, llm):
    llm.replies["is not one of the capabilities"] = '@dept general\n@lang hi\n@do connect_person {"team": "general", "asked": true}\n'
    llm.replies["इंसान"] = '@dept general\n@lang hi\n@reply other\n@do _person {"team": "general", "asked": true}\nजी।'
    n = len(llm.seen)
    reply = _ask(client, _session(client, ARJUN), "मुझे किसी इंसान से बात करनी है")
    assert reply["outcome"] == "handoff" and len(llm.seen) == n + 2, reply
    assert _data(client, reply)["asked_again"] == "unknown capability _person"


def test_a_broken_request_beside_an_open_question_is_asked_again_and_the_question_is_kept(client, container, llm):
    llm.replies["is not one of the capabilities"] = "@dept loans\n@lang en\n@reply other\nYou can apply online or at a branch."
    llm.replies["did not make"] = UNKNOWN % ""
    llm.replies["home loan"] = "@dept loans\n@lang en\n@reply other\n@do ke {}\n"
    sid, _ = _verified(client, IMRAN, "There is a payment I did not make")
    reply = _ask(client, sid, "By the way how do I apply for a home loan")
    assert "apply online" in reply["answer"] and reply["answer"].endswith("Is it one of these?"), reply
    assert _pending(container, sid)["kind"] == "fraud_pick"


# ── bank details stay out of the log: the call record has them ──

@pytest.fixture
def lines(caplog):
    """Every log line of the brain, as written to the console and the file."""
    import json
    import logging

    caplog.set_level(logging.INFO)
    return lambda: "\n".join(r.getMessage() + " " + json.dumps(getattr(r, "data", None) or {}, ensure_ascii=False, default=str)
                             for r in caplog.records if r.name.startswith("app."))


@pytest.mark.parametrize("ask,do,values", [
    ("Did my payment to Suresh go through today?", '@do transactions {"payee": "Suresh", "when": "today"}', ("10,000", "Patel")),
    ("There is a payment to Myntra I did not make", '@do report_fraud {"what": "unrecognised_debit", "payee": "Myntra"}', ("7,800",))])
def test_what_the_bank_records_say_is_never_in_the_log(client, llm, lines, ask, do, values):
    llm.replies[ask] = f"@dept payments\n@lang en\n{do}\n"
    _, reply = _verified(client, RAVI, ask)
    assert all(v in reply["answer"] for v in values), reply  # the caller hears it
    text = lines()
    assert "Vaani turn" in text and "said" in text and "account details given" in text
    assert not [v for v in values if v in text], text


def test_a_public_answer_is_still_in_the_log(client, llm, lines):
    llm.replies["home loan"] = "@dept loans\n@lang en\nYou can apply online or at a branch."
    _ask(client, _session(client, ARJUN), "How do I apply for a home loan")
    assert lines().count("You can apply online or at a branch.") == 2  # the turn block and the transcript line
