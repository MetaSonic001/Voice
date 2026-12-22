"""Vaani agent end to end through the HTTP API (AGENT_ENGINE=vaani), with a scripted model that writes the agent's
output format. Checks what code guarantees: one call for a plain answer, figures only from sources or slots,
verification before own data, values never sent to the model, other departments handed to v1."""

import re

import pytest

from app.agent.turn import Agent
from tests.kit.fakes import FakeLLM

pytestmark = [pytest.mark.integration, pytest.mark.brain]

ANJALI = "7107420369"  # dummy data: accounts ending 0001 and 0002, balance of the first ₹9,46,213
KB = b"""# AU Vaani Test Recurring Deposit
## Rates
- Recurring deposit interest rate is 6.75% for 12 months.
"""


class ScriptedLLM(FakeLLM):
    """The agent's calls get scripted replies; v1's calls (understanding, answers) go to the usual FakeLLM."""

    def __init__(self):
        self.seen: list[str] = []  # every text the agent sent, to check what the model could see

    async def stream(self, model, messages, meta, max_tokens=400, effort=None):
        if "OUTPUT FORMAT" not in messages[0]["content"]:
            async for part in super().stream(model, messages, meta, max_tokens, effort):
                yield part
            return
        self.seen.append("\n".join(m["content"] for m in messages[1:]))
        meta.update(model=model, ttft_ms=1, latency_ms=1, prompt_tokens=0, completion_tokens=0, retries=0)
        for part in re.split(r"(\s+)", self.reply("\n".join(m["content"] for m in messages[1:] if m["role"] == "user"))):
            yield part

    @staticmethod
    def reply(last: str) -> str:
        if "Result of kb_search" in last and "documents" in last.rsplit("Caller now:", 1)[-1]:
            return "@dept deposits\n@lang en\nLet me check the specific document list for that."
        if "Result of kb_search" in last and "locker" in last:
            return "@dept deposits\n@lang en\n@cannot\nI don't have the locker charges."
        if "Result of kb_search" in last and "rd interest" in last.rsplit("Caller now:", 1)[-1].lower():
            return "@dept deposits\n@lang en\n@do not\nThe recurring deposit rate is 6.75% for 12 months."  # office: stray @do
        if "Result of kb_search" in last:
            return "@dept deposits\n@lang en\nThe recurring deposit rate is 6.75% for 12 months."
        if "Result of transactions" in last:
            return "@dept deposits\n@lang en\nYour latest one is a {txn.1.kind} of {txn.1.amount} on {txn.1.date}."
        q = last.rsplit("Caller now:", 1)[-1].lower()
        if "leave the card as it is" in q and "OPEN QUESTION" in last:
            return "@dept cards\n@lang en\n@reply no\n"
        if "statement copy" in q:  # office smoke A1 / A3, 22 Dec: the @dept line forgotten
            return "@lang en\nYou can ask for that here. Which month do you need?"
        if "go back" in q:
            return "@dept cards\n@lang en\n@do resume\nShall I block it?"  # the words are never said: code asks
        if "loan चाहिए" in q:
            return "@dept loans\n@lang hi\nआपको कौन सा loan चाहिए: home, personal, gold, vehicle या business?"
        if "apply for the loan" in q:
            return "@dept other sales"
        if "personal loan" in q:  # a new topic in the middle of a card confirmation (no figure: no source here)
            return "@dept loans\n@lang en\nI can help with a personal loan. Our loans team can share the current offers."
        if "savings rate" in q:
            return "@dept deposits\n@lang en\nWhich savings account do you mean, Ivy or Zenith?"
        if "cheque book" in q:
            return "@dept other handover\n"
        if "freeze my card" in q:  # office C1, 23 Dec: after the keypad code the model wrote "@do resume"
            if "NOT verified" in last:
                return '@dept cards\n@lang en\n@do card_action {"type": "block", "card": "debit", "block": ""}\nSure.'
            return "@dept cards\n@lang en\n@do resume\n"
        if "block" in q:
            how = "temporary" if "temporarily" in q else ""  # not said: code asks "temporarily or permanently?"
            if "NOT verified" in last:
                return f'@dept cards\n@lang en\n@do card_action {{"type": "block", "card": "debit", "block": "{how}"}}\nSure.'
            return (f'@dept cards\n@lang en\n@do card_action {{"type": "block", "card": "debit", "block": "{how}"}}\n'
                    "Done, your card is blocked.")  # never said: code's confirmation line is
        if "lounge" in q:
            return "@dept cards\n@lang en\n@cannot"
        if "both accounts" in q:
            return '@dept deposits\n@lang en\n@do transactions {"account": "all", "count": 5}\nLet me pull those up.'
        if "ending 0001" in q:
            return '@dept deposits\n@lang en\n@do transactions {"account": "acct.1", "count": 3}\nLet me pull those up.'
        if "transactions" in q:
            return '@dept deposits\n@lang en\n@do transactions {"count": 3}\nLet me pull those up.'
        if "my balance" in q:
            if "NOT verified" in last:
                return "@dept deposits\n@lang en\n@do verify {}\nSure, one quick check first."
            return "@dept deposits\n@lang en\nYour {acct.1.type} ending {acct.1.last4} has {acct.1.balance}."
        if "documents" in q:
            return '@dept deposits\n@lang en\n@do kb_search {"query": "recurring deposit rate"}\nLet me check that.'
        if "locker" in q:
            return '@dept deposits\n@lang en\n@do kb_search {"query": "locker charges"}\nLet me look that up.'
        if "safe box" in q:  # office B2, 23 Dec: only a "let me check" line, and no @do
            return "@dept deposits\n@lang en\nLet me check the safe box sizes for you."
        if "pension" in q:
            return "@dept deposits\n@lang en\n@cannot"
        if "bonus" in q:
            return "@dept deposits\n@lang en\nThe bonus rate is 9.99% this month."
        if "rd rate" in q or "rd interest" in q:
            return '@dept deposits\n@lang en\n@do kb_search {"query": "recurring deposit interest rate"}\nLet me look that up.'
        if "recurring deposit" in q and "6.75%" in last:
            return "@dept deposits\n@lang en\nThe recurring deposit rate is 6.75% for 12 months."
        return "@dept general\n@lang en\nHow can I help you today?"


@pytest.fixture(scope="module")
def llm(client, container):
    r = client.post("/api/v1/documents", files={"file": ("vaani-kb.md", KB)}, data={"category": "deposits"})
    assert r.status_code == 201, r.text
    container.worker.run_pending()
    scripted = ScriptedLLM()
    c = container.conversation
    c.agent = Agent(scripted, c.retriever, container.settings, c.auth, c.journeys, c.traces, auth_step=c._auth_step)
    yield scripted
    c.agent = None
    client.delete(f"/api/v1/documents/{r.json()['id']}", params={"purge": "true"})  # the session's other tests don't see it


def _session(client, caller=ANJALI) -> str:
    return client.post("/api/v1/sessions", json={"caller_number": caller}).json()["id"]


def _ask(client, sid: str, question: str) -> dict:
    return client.post("/api/v1/ask", json={"question": question, "session_id": sid}).json()


def _vaani(client, reply: dict) -> dict:
    return client.get(f"/api/v1/traces/{reply['trace_id']}").json()["data"]


def test_product_answer_in_one_call_from_the_early_search(client, llm):
    before = len(llm.seen)
    reply = _ask(client, _session(client), "What is the recurring deposit interest rate?")
    assert reply["outcome"] == "answered" and "6.75%" in reply["answer"], reply
    data = _vaani(client, reply)
    assert data["vaani"]["department"] == "deposits" and data["vaani_search"]["ready"]
    assert len(llm.seen) - before == 1 and reply["citations"]


def test_search_asked_by_the_model_then_bridge_and_answer(client, llm):
    reply = _ask(client, _session(client), "RD rate?")
    assert reply["outcome"] == "answered" and reply["answer"].startswith("Let me look that up.")
    assert "6.75%" in reply["answer"]
    assert _vaani(client, reply)["vaani"]["capability"]["name"] == "kb_search"


def _shown(text: str) -> list[str]:
    """The passages in one message, by their first line without the number ("[3] path (source)" -> "path (source)")."""
    return [line.split("] ", 1)[1] for line in text.splitlines() if re.match(r"^\[\d+\] ", line)]


def test_a_re_search_shows_no_passage_twice_and_a_stray_do_line_is_not_a_refusal(client, llm):
    """Office 22-23 Dec: the second call saw the same passages twice and wrote @cannot, or wrote "@do not" and code
    refused. Now only new passages are shown (the repeats are counted), and a @do naming no capability is ignored."""
    reply = _ask(client, _session(client), "RD interest rate please?")
    assert reply["outcome"] == "answered" and "6.75%" in reply["answer"], reply
    first, result = llm.seen[-1].rsplit("Result of kb_search", 1)
    assert not set(_shown(first)) & set(_shown(result))
    data = _vaani(client, reply)
    assert data["vaani"]["capability"]["name"] == "kb_search" and not data["vaani"].get("refused_because")


def test_a_let_me_check_line_with_nothing_run_is_not_said_as_the_answer(client, llm):
    reply = _ask(client, _session(client), "What safe box sizes do you have?")
    assert reply["outcome"] == "refused" and "let me check" not in reply["answer"].lower(), reply


def test_an_invented_figure_is_never_said(client, llm):
    reply = _ask(client, _session(client), "Is there a bonus rate on deposits this month?")
    assert reply["outcome"] == "refused" and "9.99" not in reply["answer"]
    assert _vaani(client, reply)["vaani"]["dropped"][0]["why"] == "figure"


def test_no_answer_is_said_by_code_with_an_offer_of_a_colleague(client, llm):
    """A2 (office, 20 Dec): the model said "I don't have that" as an answer; now it writes @cannot and code refuses."""
    after_search = _ask(client, _session(client), "What are the locker charges?")
    assert after_search["outcome"] == "refused", after_search
    assert after_search["answer"].startswith("Let me look that up.") and "colleague" in after_search["answer"]
    assert "I don't have the locker" not in after_search["answer"]
    assert _vaani(client, after_search)["vaani"]["outcome"] == "refused"
    at_once = _ask(client, _session(client), "Do you have a pension scheme?")
    assert at_once["outcome"] == "refused" and at_once["answer"].startswith("I'm sorry"), at_once


def test_a_second_let_me_check_is_held_back_and_refused(client, llm):
    """A2 (office, 21 Dec, home loan documents): after the search the model only said "Let me check the specific
    document list" and the turn counted as answered. It is now held back and code says the refusal line."""
    reply = _ask(client, _session(client), "What documents do I need for a recurring deposit?")
    assert reply["outcome"] == "refused", reply
    assert "document list" not in reply["answer"] and "colleague" in reply["answer"]
    assert any(d["why"] == "bridge" for d in _vaani(client, reply)["vaani"]["dropped"])


def test_a_new_question_after_the_colleague_offer_stays_with_vaani(client, llm):
    """A2 (office, 21 Dec): after a refusal offered a colleague, the next question went to v1 for the rest of the call."""
    sid = _session(client)
    assert _ask(client, sid, "Do you have a pension scheme?")["outcome"] == "refused"
    nxt = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert nxt["outcome"] == "answered" and "6.75%" in nxt["answer"], nxt
    assert _vaani(client, nxt).get("vaani", {}).get("engine") == "vaani"


def test_own_data_needs_the_keypad_then_slots_are_filled_by_code(client, llm):
    sid = _session(client)
    first = _ask(client, sid, "What is my balance?")
    assert first["outcome"] == "auth_required" and "9,46,213" not in first["answer"]
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    ok = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()
    assert ok["auth"]["status"] == "verified"
    assert "₹9,46,213" in ok["reply"]["answer"] and "0001" in ok["reply"]["answer"], ok["reply"]
    data = _vaani(client, ok["reply"])
    assert "acct.1.balance" in data["vaani"]["slots_used"] and data["grounding"]["level"] == "high"

    which = _ask(client, sid, "Show me my last transactions")  # two accounts, none named: code asks, by last four
    assert which["outcome"] == "clarify" and "0001" in which["answer"] and "0002" in which["answer"], which
    before = len(llm.seen)
    tx = _ask(client, sid, "The one ending 0001")
    assert tx["outcome"] == "answered" and "₹" in tx["answer"], tx
    assert len(llm.seen) == before + 1  # code says the rows (amounts included): no second call (office C2, 23 Dec)
    assert _vaani(client, tx)["vaani"]["capability"]["rows"] >= 1
    both = _ask(client, sid, "Show my last 5 transactions in both accounts")  # office B2, 22 Dec: was asked "which?"
    assert both["outcome"] == "answered" and "₹" in both["answer"], both
    assert _vaani(client, both)["vaani"]["capability"]["account"] == "all"

    # the model never saw a value, a name or a full account number: only slot ids and yes/no facts
    seen = "\n".join(llm.seen)
    assert "9,46,213" not in seen and "946213" not in seen and "Anjali" not in seen


def test_other_departments_and_fraud_words_stay_with_v1(client, llm):
    sid = _session(client)
    cheque = _ask(client, sid, "I need a new cheque book")
    assert _vaani(client, cheque).get("vaani_to_v1") == "department handover"
    before = len(llm.seen)
    fraud = _ask(client, _session(client), "someone took money from my account without my permission")
    assert len(llm.seen) == before and _vaani(client, fraud).get("vaani_to_v1") == "risk"
    lost = _ask(client, _session(client), "I lost my debit card, please block it")
    assert len(llm.seen) == before and _vaani(client, lost).get("vaani_to_v1") == "risk"  # fraud first, in code


def test_a_card_block_is_confirmed_by_code_and_done_only_after_yes(client, container, llm):
    """Cards on Vaani (ADR 0041): the model only fills the request. v1's card journey says the confirmation line, the
    caller's yes is read in code, the bank is updated and read back, and only then is "done" said with a reference."""
    sid = _session(client)
    first = _ask(client, sid, "Please block my debit card temporarily")
    assert first["outcome"] == "auth_required", first
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    ok = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    data = _vaani(client, ok)
    assert data["vaani"]["department"] == "cards" and data["vaani"]["capability"]["name"] == "card_action"
    assert len(data["vaani_llm"]) == 1 and "Done" not in ok["answer"]  # code's lines, no second LLM call
    if ok["outcome"] == "clarify":  # two debit cards: v1's journey asks which one; the reply is read in code
        assert data["journey"]["waiting_for"] == "action_target", data["journey"]
        ok = _ask(client, sid, re.findall(r"\b\d{4}\b", ok["answer"])[0])
    assert ok["outcome"] == "confirm" and "?" in ok["answer"], ok
    customer = container.conversation.auth.verified_customer(sid)
    card = next(c for c in customer.debit_cards if c.last4 in ok["answer"])
    assert card.status == "active"  # nothing changed before the yes

    done = _ask(client, sid, "yes")
    assert done["outcome"] == "action_done", done
    after = container.conversation.auth.verified_customer(sid)
    assert next(c for c in after.debit_cards if c.id == card.id).status == "temp_blocked"
    container.bank.update_card(after.cif, "debit", card.id, {"status": "active"}, "unblock", key=f"undo-{sid}")


def test_a_card_question_with_no_source_is_refused_and_offers_the_card_team(client, llm):
    reply = _ask(client, _session(client), "Do you give lounge access on debit cards?")
    assert reply["outcome"] == "refused" and "colleague" in reply["answer"], reply
    assert _vaani(client, reply)["vaani"]["department"] == "cards"


def test_memory_keeps_a_line_per_turn(client, container, llm):
    sid = _session(client)
    _ask(client, sid, "What is the recurring deposit interest rate?")
    _ask(client, sid, "hello there my friend")
    state = container.conversation.states.load(sid)
    assert [line.split(":")[0] for line in state.agent["ledger"]] == ["T1 deposits", "T2 general"]


def test_a_side_question_during_a_card_block_is_answered_then_the_block_is_asked_again(client, container, llm):
    """The task stack (ADR 0041): the caller leaves "Shall I block ...?" for a side question. Vaani answers it, then
    asks the same confirmation again (in code, word for word); the caller's yes then blocks the card."""
    sid = _session(client)
    first = _ask(client, sid, "Please block my debit card temporarily")
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    ask = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    if ask["outcome"] == "clarify":
        ask = _ask(client, sid, re.findall(r"\b\d{4}\b", ask["answer"])[0])
    assert ask["outcome"] == "confirm", ask
    confirmation = ask["answer"]

    side = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert "6.75%" in side["answer"], side
    assert side["answer"].endswith(confirmation) and "back to your earlier request" in side["answer"], side
    data = _vaani(client, side)
    assert data["vaani_parked"] == "action" and data["vaani_resumed"] == "action"

    done = _ask(client, sid, "yes")
    assert done["outcome"] == "action_done", done
    after = container.conversation.auth.verified_customer(sid)
    blocked = [c for c in after.debit_cards if c.status == "temp_blocked"]
    assert blocked
    for card in blocked:
        container.bank.update_card(after.cif, "debit", card.id, {"status": "active"}, "unblock", key=f"undo2-{sid}")


def test_saying_no_with_a_side_question_drops_the_block(client, container, llm):
    sid = _session(client)
    first = _ask(client, sid, "Please block my debit card temporarily")
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    ask = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    if ask["outcome"] == "clarify":
        ask = _ask(client, sid, re.findall(r"\b\d{4}\b", ask["answer"])[0])
    left = _ask(client, sid, "no, leave it")
    assert "back to your earlier request" not in left["answer"]
    assert not container.conversation.traces.pending(sid) or container.conversation.traces.pending(sid)["kind"] != "action"

def test_a_no_followed_by_a_question_answers_it_and_does_not_ask_the_block_again(client, container, llm):
    """Smoke E1, office 22 Dec: "No, leave it. What is my balance in both accounts?" got the balance, then "Shall I go
    ahead?" about the card once more."""
    sid = _session(client)
    _confirmation(client, sid)
    reply = _ask(client, sid, "No, leave it. What is my balance?")
    assert "9,46,213" in reply["answer"] and "go ahead" not in reply["answer"], reply
    assert (container.conversation.traces.pending(sid) or {}).get("kind") != "action"
    assert _vaani(client, reply)["vaani"]["tasks_after"] == []


def test_a_forgotten_department_line_keeps_the_calls_department(client, llm):
    sid = _session(client)
    _ask(client, sid, "What is the recurring deposit interest rate?")
    reply = _ask(client, sid, "Can I get a statement copy from you?")
    data = _vaani(client, reply)
    assert data["vaani"]["department"] == "deposits" and data["department_from"] == "code" and "month" in reply["answer"]


def _confirmation(client, sid):
    first = _ask(client, sid, "Please block my debit card temporarily")
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    ask = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    if ask["outcome"] == "clarify":
        ask = _ask(client, sid, re.findall(r"\b\d{4}\b", ask["answer"])[0])
    assert ask["outcome"] == "confirm", ask
    return ask["answer"]


def test_a_short_side_question_is_answered_not_swallowed_by_the_confirmation(client, container, llm):
    """Office A2, 21 Dec: v1 took a question of 6 words or fewer as being about the open question. "What is the RD
    rate?" (5 words) during a card confirmation is a new request: answered, then the confirmation is asked again."""
    sid = _session(client)
    confirmation = _confirmation(client, sid)
    side = _ask(client, sid, "What is the RD rate?")
    assert "6.75%" in side["answer"] and side["answer"].endswith(confirmation), side
    assert _ask(client, sid, "no")["outcome"] == "cancelled"


def test_a_clarifying_side_answer_keeps_the_request_parked_until_the_caller_goes_back(client, container, llm):
    sid = _session(client)
    confirmation = _confirmation(client, sid)
    side = _ask(client, sid, "And what is the savings rate on my account type?")
    assert side["answer"].endswith("?") and confirmation not in side["answer"]  # its own question first
    back = _ask(client, sid, "ok forget that, go back to the card")
    assert back["answer"] == confirmation and back["outcome"] == "confirm", back
    assert _vaani(client, back)["vaani_resumed"] == "action"
    assert _ask(client, sid, "no")["outcome"] == "cancelled"  # the demo card is never changed


def test_a_new_question_after_a_colleague_offer_is_answered(client, llm):
    """Office A2 T5, 21 Dec: after "shall I connect you?", "What is my account balance?" got the offer again."""
    sid = _session(client)
    offer = _ask(client, sid, "What is the pension scheme rate?")
    assert offer["outcome"] == "refused"
    nxt = _ask(client, sid, "What is my balance?")
    assert nxt["outcome"] == "auth_required" and "connect you" not in nxt["answer"].lower(), nxt


def test_a_plain_greeting_needs_no_llm_call(client, llm):
    sid = _session(client)
    before = len(llm.seen)
    reply = _ask(client, sid, "Hello")
    assert reply["outcome"] == "smalltalk" and len(llm.seen) == before, reply


def test_a_new_request_after_a_colleague_offer_is_not_a_yes(client, llm):
    """Office A2, 22 Dec: "Please block my debit card for now" after "shall I connect you?" was read as yes ("please")
    and the caller was handed over."""
    sid = _session(client)
    assert _ask(client, sid, "What is the pension scheme rate?")["outcome"] == "refused"
    nxt = _ask(client, sid, "Please block my debit card for now")
    assert nxt["outcome"] != "handoff" and "connecting you" not in nxt["answer"].lower(), nxt


def test_a_conversation_kb_then_an_action_then_a_new_topic_keeps_the_action_and_records_every_step(client, container, llm):
    """The owner's flow: a product question, a card block up to its confirmation, then "I want to take a personal
    loan" instead of yes or no. The loan is answered, the block is asked again word for word, and each turn's record
    shows what was sent, what the model wrote, the header, the decision and the task stack before and after."""
    sid = _session(client)
    kb = _ask(client, sid, "What is the recurring deposit interest rate?")
    rec = _vaani(client, kb)["vaani"]
    first = rec["calls"][0]
    assert first["call"] == 1 and first["output"].startswith("@dept deposits")
    assert "Caller now: What is the recurring deposit interest rate?" in first["messages"][-1]["content"]
    assert "OUTPUT FORMAT" in first["system"] and first["system_chars"] == len(first["system"])  # full text: turn 1
    assert rec["header"] == {"department": "deposits", "other": None, "language": "en", "capability": None,
                             "args": {}, "bad_args": False, "cannot": False}
    assert rec["decision"] == "answer" and rec["tasks_before"] == [] and rec["tasks_after"] == []

    confirmation = _confirmation(client, sid)
    switch = _ask(client, sid, "Actually, I want to take a personal loan instead")
    assert "personal loan" in switch["answer"] and switch["answer"].endswith(confirmation), switch
    rec = _vaani(client, switch)["vaani"]
    assert rec["parked"] == "action" and rec["resumed"] == "action"
    assert "system" not in rec["calls"][0] and rec["calls"][0]["system_sha"] == first["system_sha"]  # by fingerprint
    assert rec["header"]["department"] == "loans" and rec["tasks_after"] == []  # asked again: off the stack
    assert container.conversation.traces.pending(sid)["kind"] == "action"  # the block's yes/no is open again
    assert _ask(client, sid, "no")["outcome"] == "cancelled"  # the demo card is never changed


def test_a_new_topic_at_temporarily_or_permanently_asks_that_question_again_word_for_word(client, container, llm):
    """Office conversation C1, 22 Dec: the loan question came while "temporarily or permanently?" was open. The question
    asked again was history's privacy placeholder ("(customer information was handled ...)"), and the block was lost:
    "No, leave the card as it is" then went to the model instead of cancelling."""
    sid = _session(client)
    first = _ask(client, sid, "Please block my debit card")
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    which = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    assert which["outcome"] == "clarify" and "temporar" in which["answer"].lower(), which
    switch = _ask(client, sid, "Actually, I want to take a personal loan instead")
    assert "personal loan" in switch["answer"] and switch["answer"].endswith(which["answer"]), switch
    assert "customer information" not in switch["answer"]
    assert container.conversation.traces.pending(sid)["kind"] == "block_type"  # open again: the caller's reply goes to it
    assert _ask(client, sid, "No, leave the card as it is")["outcome"] == "cancelled"


def test_resume_right_after_the_keypad_code_runs_the_request_that_waited_for_it(client, container, llm):
    """Office C1, 23 Dec: nothing was parked (the block only waited for the code), the model wrote "@do resume" and
    code refused with "I don't have the details". Now code runs the waiting request."""
    sid = _session(client)
    first = _ask(client, sid, "Please freeze my card")
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    reply = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    assert reply["outcome"] == "clarify" and "temporar" in reply["answer"].lower(), reply
    assert _vaani(client, reply)["vaani"]["capability"]["name"] == "card_action"
    assert _ask(client, sid, "no")["outcome"] == "cancelled"


def test_the_task_stack_shows_a_parked_request_and_its_arguments(client, container, llm):
    sid = _session(client)
    confirmation = _confirmation(client, sid)
    side = _ask(client, sid, "And what is the savings rate on my account type?")  # answered with its own question
    after = _vaani(client, side)["vaani"]["tasks_after"]
    assert len(after) == 1 and after[0]["status"] == "parked" and after[0]["waiting_for"] == "action"
    assert after[0]["question"] == confirmation[:160] and after[0]["pending"]  # what code asks again, and its slots
    back = _ask(client, sid, "ok forget that, go back to the card")
    rec = _vaani(client, back)["vaani"]
    assert rec["tasks_before"] == after and rec["header"]["capability"] == "resume" and rec["tasks_after"] == []
    assert _ask(client, sid, "no")["outcome"] == "cancelled"


def test_the_system_prompt_is_served_with_the_fingerprint_turns_record(client, llm):
    reply = _ask(client, _session(client), "What is the recurring deposit interest rate?")
    sha = _vaani(client, reply)["vaani"]["calls"][0]["system_sha"]
    served = client.get("/api/v1/agent/system-prompt").json()
    assert served["sha"] == sha and "OUTPUT FORMAT" in served["text"] and served["tools"] == "on"


def test_tools_off_answers_from_the_kb_and_hands_everything_else_to_a_colleague(client, container, llm, monkeypatch):
    """AGENT_TOOLS=off: no bank data, no keypad check, no card action. The request is named by the model as usual;
    code says it can't and offers that team's colleague. Knowledge answers are unchanged."""
    monkeypatch.setattr(container.settings, "agent_tools", "off")
    sid = _session(client)
    kb = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert kb["outcome"] == "answered" and "6.75%" in kb["answer"], kb
    for question in ("What is my balance?", "Please block my debit card temporarily"):
        reply = _ask(client, sid, question)
        assert reply["outcome"] == "confirm" and not reply.get("auth"), reply  # no keypad code was sent
        assert reply["answer"].startswith("I can't do that for you on this call.") and "connect you" in reply["answer"]
        rec = _vaani(client, reply)["vaani"]
        assert rec["decision"] == "handover" and rec["decision_reason"].startswith("tools switched off")
        assert container.conversation.traces.pending(sid)["kind"] == "handoff"
        _ask(client, sid, "no")
    assert container.conversation.auth.verified_customer(sid) is None


def test_a_long_no_without_a_new_request_cancels_the_block(client, container, llm):
    """Conversation test C1, 22 Dec: "No, leave the card as it is" (7 words) after the block was asked again went to
    the model; the block was neither cancelled nor done. A no longer than five words still cancels unless it carries
    a new request ("No, I want a home loan instead")."""
    sid = _session(client)
    _confirmation(client, sid)
    assert _ask(client, sid, "No, leave the card as it is")["outcome"] == "cancelled"
    sid = _session(client)  # a fresh call: the keypad code is asked again
    _confirmation(client, sid)
    nxt = _ask(client, sid, "no, I want to take a personal loan instead")
    assert nxt["outcome"] != "cancelled" and "personal loan" in nxt["answer"], nxt


# ── a lost card is never forgotten (call d53a29cd, 22 Dec) ──

RAVI = "9000000101"  # two credit cards: 6712 and 2208
LOST_HI = "अच्छा, actually मेरा credit card खो गया है। क्या आप मुझे मदद कर सकते हो?"


def _lost(client) -> tuple[str, dict]:
    sid = _session(client, RAVI)
    first = _ask(client, sid, LOST_HI)
    assert first["outcome"] == "auth_required", first
    code = re.search(r"\b(\d{6})\b", first["auth"]["simulated_sms"]).group(1)
    which = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    assert which["outcome"] == "clarify" and "6712" in which["answer"] and "2208" in which["answer"], which
    return sid, which


def test_a_loan_question_in_the_middle_of_a_lost_card_is_answered_then_the_card_is_asked_again(client, container, llm):
    sid, which = _lost(client)
    loan = _ask(client, sid, "मुझे loan चाहिए, क्या आप loan दे सकते हो?")
    assert "personal" in loan["answer"] and "7781" not in loan["answer"], loan  # was: four cards read out
    again = _ask(client, sid, "personal loan")  # their answer to "which loan?", then straight back to the card
    assert again["answer"].endswith(which["answer"]), again
    assert container.conversation.traces.pending(sid)["kind"] == "action_target"
    # a "no" that only changes the subject does not drop a lost card
    subject = _ask(client, sid, "नहीं नहीं, मुझे loan चाहिए।")
    assert "personal" in subject["answer"], subject
    back = _ask(client, sid, "personal loan")
    assert back["answer"].endswith(which["answer"]), back
    confirm = _ask(client, sid, "6712")
    assert confirm["outcome"] == "confirm" and "6712" in confirm["answer"], confirm
    assert _ask(client, sid, "no")["outcome"] == "cancelled"  # a plain no to the block is respected
    after = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert "6712" not in after["answer"] and "2208" not in after["answer"], after


def test_a_lost_card_is_asked_again_after_a_turn_v1_answered(client, container, llm):
    sid, which = _lost(client)
    reply = _ask(client, sid, "Can someone apply for the loan for me now?")
    assert _vaani(client, reply).get("vaani_to_v1") == "department sales"
    if not reply["answer"].endswith(which["answer"]):  # v1 left a question of its own open: the card waits for the next turn
        assert container.conversation.traces.pending(sid) and container.conversation.states.load(sid).agent["tasks"], reply
        reply = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert reply["answer"].endswith(which["answer"]), reply
    assert container.conversation.traces.pending(sid)["kind"] == "action_target"


def test_a_goodbye_with_a_lost_card_still_open_is_reminded_once(client, container, llm):
    sid, which = _lost(client)
    bye = _ask(client, sid, "ok bye")
    assert bye["answer"].endswith(which["answer"]), bye
    assert "6712" not in _ask(client, sid, "ok bye")["answer"]


def test_leaving_a_lost_card_in_clear_words_drops_it(client, container, llm):
    sid, which = _lost(client)
    assert _ask(client, sid, "No, leave it")["outcome"] == "cancelled"
    after = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert "6.75%" in after["answer"] and "6712" not in after["answer"], after


@pytest.mark.parametrize("first,card", [("Please block my debit card temporarily", "3390"), (LOST_HI, "6712")])
def test_changing_topic_before_the_keypad_code_keeps_the_card_request(client, llm, first, card):
    """Block or lost card, then an FD question instead of the code: answered, and the code still goes back to the card."""
    sid = _session(client, RAVI)
    asked = _ask(client, sid, first)
    code = re.search(r"\b(\d{6})\b", asked["auth"]["simulated_sms"]).group(1)
    assert "6.75%" in _ask(client, sid, "What is the recurring deposit interest rate?")["answer"]
    which = client.post("/api/v1/auth/verify", json={"session_id": sid, "code": code}).json()["reply"]
    assert which["outcome"] == "clarify" and card in which["answer"], which
    after = _ask(client, sid, "What is the recurring deposit interest rate?")
    assert "6.75%" in after["answer"] and after["answer"].endswith(which["answer"]), after
