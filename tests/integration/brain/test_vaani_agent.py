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
        if "Result of kb_search" in last:
            return "@dept deposits\n@lang en\nThe recurring deposit rate is 6.75% for 12 months."
        if "Result of transactions" in last:
            return "@dept deposits\n@lang en\nYour latest one is a {txn.1.kind} of {txn.1.amount} on {txn.1.date}."
        q = last.rsplit("Caller now:", 1)[-1].lower()
        if "go back" in q:
            return "@dept cards\n@lang en\n@do resume\nShall I block it?"  # the words are never said: code asks
        if "savings rate" in q:
            return "@dept deposits\n@lang en\nWhich savings account do you mean, Ivy or Zenith?"
        if "cheque book" in q:
            return "@dept other handover\n"
        if "block" in q:
            if "NOT verified" in last:
                return '@dept cards\n@lang en\n@do card_action {"type": "block", "card": "debit", "block": "temporary"}\nSure.'
            return ('@dept cards\n@lang en\n@do card_action {"type": "block", "card": "debit", "block": "temporary"}\n'
                    "Done, your card is blocked.")  # never said: code's confirmation line is
        if "lounge" in q:
            return "@dept cards\n@lang en\n@cannot"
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
        if "pension" in q:
            return "@dept deposits\n@lang en\n@cannot"
        if "bonus" in q:
            return "@dept deposits\n@lang en\nThe bonus rate is 9.99% this month."
        if "rd rate" in q:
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
    tx = _ask(client, sid, "The one ending 0001")
    assert tx["outcome"] == "answered" and "₹" in tx["answer"], tx
    assert _vaani(client, tx)["vaani"]["capability"]["rows"] >= 1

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
