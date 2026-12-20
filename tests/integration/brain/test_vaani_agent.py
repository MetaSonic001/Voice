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
        for part in re.split(r"(\s+)", self.reply(messages[-1]["content"])):
            yield part

    @staticmethod
    def reply(last: str) -> str:
        if "Result of kb_search" in last:
            return "@dept products\n@lang en\nThe recurring deposit rate is 6.75% for 12 months."
        if "Result of transactions" in last:
            return "@dept accounts\n@lang en\nYour latest one is a {txn.1.kind} of {txn.1.amount} on {txn.1.date}."
        q = last.rsplit("Caller now:", 1)[-1].lower()
        if "block" in q:
            return "@dept other cards\n"
        if "transactions" in q:
            return '@dept accounts\n@lang en\n@do transactions {"count": 3}\nLet me pull those up.'
        if "my balance" in q:
            if "NOT verified" in last:
                return "@dept accounts\n@lang en\n@do verify {}\nSure, one quick check first."
            return "@dept accounts\n@lang en\nYour {acct.1.type} ending {acct.1.last4} has {acct.1.balance}."
        if "bonus" in q:
            return "@dept products\n@lang en\nThe bonus rate is 9.99% this month."
        if "rd rate" in q:
            return '@dept products\n@lang en\n@do kb_search {"query": "recurring deposit interest rate"}\nLet me look that up.'
        if "recurring deposit" in q and "6.75%" in last:
            return "@dept products\n@lang en\nThe recurring deposit rate is 6.75% for 12 months."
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
    assert data["vaani"]["department"] == "products" and data["vaani_search"]["ready"]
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

    tx = _ask(client, sid, "Show me my last transactions")
    assert tx["outcome"] == "answered" and "₹" in tx["answer"], tx
    assert _vaani(client, tx)["vaani"]["capability"]["rows"] >= 1

    # the model never saw a value, a name or a full account number: only slot ids and yes/no facts
    seen = "\n".join(llm.seen)
    assert "9,46,213" not in seen and "946213" not in seen and "Anjali" not in seen


def test_other_departments_and_fraud_words_stay_with_v1(client, llm):
    sid = _session(client)
    card = _ask(client, sid, "Please block my debit card")
    assert _vaani(client, card).get("vaani_to_v1") == "department cards"
    before = len(llm.seen)
    fraud = _ask(client, _session(client), "someone took money from my account without my permission")
    assert len(llm.seen) == before and _vaani(client, fraud).get("vaani_to_v1") == "risk"


def test_memory_keeps_a_line_per_turn(client, container, llm):
    sid = _session(client)
    _ask(client, sid, "What is the recurring deposit interest rate?")
    _ask(client, sid, "hello there my friend")
    state = container.conversation.states.load(sid)
    assert [line.split(":")[0] for line in state.agent["ledger"]] == ["T1 products", "T2 general"]
