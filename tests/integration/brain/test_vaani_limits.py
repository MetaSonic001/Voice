"""The agent's limits and the causes behind call 3fb137b3 (24 Dec), through the whole brain with a fake model."""

import asyncio
import time

import pytest

from tests.integration.brain.test_vaani_replies import ANJALI, _ask, _data, _verified, llm  # noqa: F401 - llm is a fixture

pytestmark = [pytest.mark.integration, pytest.mark.brain]


def _session(client):
    return client.post("/api/v1/sessions", json={"caller_number": ANJALI}).json()["id"]


def test_a_model_that_repeats_a_line_still_connects_the_caller(client, llm):
    """Office D15, 24 Dec: 375 s on one reply."""
    llm.replies["to a human"] = ('@dept general\n@lang en\n@do connect_person {"team": "general", "asked": true, "about": "a person"}\n'
                                 + '@also {"label": "a person", "ask": "a human"}\n' * 3000)
    reply = _ask(client, _session(client), "I want to talk to a human")
    call = _data(client, reply)["vaani_llm"][0]
    assert reply["outcome"] == "handoff", reply
    assert call["stopped"] == "repeating" and call["usage_estimated"] and call["completion_tokens"] > 0
    assert len(_data(client, reply)["vaani"]["calls"][0]["output"]) < 1000  # the rest was never read


@pytest.mark.parametrize("words, said", [("The first part is this. And then it goes on and", "The first part is this."), ("", None)])
def test_a_model_that_never_finishes_is_stopped(client, container, llm, monkeypatch, words, said):
    async def endless(model, messages, meta, max_tokens=None, effort=None):
        meta.update(model=model, ttft_ms=1)
        if words:
            yield f"@dept general\n@lang en\n{words}"
        while True:
            await asyncio.sleep(0.05)
            if words:
                yield " on"

    monkeypatch.setattr(container.settings, "agent_llm_max_s", 0.5)
    monkeypatch.setattr(container.conversation.agent, "llm", type("Slow", (), {"stream": staticmethod(endless)})())
    began = time.perf_counter()
    reply = _ask(client, _session(client), "Tell me about lockers at your branches")
    assert time.perf_counter() - began < 5
    if said:
        assert reply["answer"] == said, reply  # the whole sentence, not the half one
    else:
        assert reply["outcome"] == "error" and reply["answer"], reply


def test_the_format_line_copied_by_the_model_is_not_a_request(client, llm):
    """Turn 1 of the call: @also {"label": "...", "ask": "..."} became "your other question" for the rest of it."""
    llm.replies["about lockers"] = '@dept general\n@lang en\n@also {"label": "...", "ask": "..."}\nWe have lockers.'
    sid = _session(client)
    assert _ask(client, sid, "Tell me about lockers")["answer"] == "We have lockers."
    llm.replies["and the size"] = "@dept general\n@lang en\nIt depends on the branch."
    _ask(client, sid, "and the size of them")
    assert "Still open" not in llm.seen[-1] and "other question" not in llm.seen[-1]


def test_no_question_with_nothing_open_is_not_a_refusal(client, llm):
    """Turn 3: "No no question." """
    llm.replies["no no question"] = "@dept general\n@lang en\n@reply no\n"
    reply = _ask(client, _session(client), "No no question here")
    assert reply["answer"] == "Is there anything else I can check for you?" and reply["outcome"] == "clarify", reply


def test_a_new_request_with_the_same_small_words_is_kept(client, llm):
    """Review, 26 Dec: "what is my balance" was taken for the earlier "what is my FD rate" and lost."""
    llm.replies["fd rate"] = "@dept deposits\n@lang en\nWhich tenure do you want?"
    sid = _session(client)
    _ask(client, sid, "What is my FD rate")
    llm.replies["about lockers"] = '@dept general\n@lang en\n@also {"label": "your balance", "ask": "What is my balance"}\nWe have lockers.'
    reply = _ask(client, sid, "About lockers batao aur balance bhi")
    assert "your balance" in reply["answer"], reply


def test_hidden_names_are_forgotten_when_verification_ends(client, container):
    sid = _session(client)
    hidden = container.conversation.agent.hidden
    hidden.add(sid, "paid Suresh", "paid [NAME_1]")
    assert sid in hidden._calls
    client.post("/api/v1/auth/end", json={"session_id": sid})
    assert sid not in hidden._calls


def test_the_callers_details_are_read_beside_the_pii_check(client, container, llm, monkeypatch):
    """One after the other they cost every verified turn about 0.2 s more."""
    llm.replies["block my debit"] = '@dept cards\n@lang en\n@do card_action {"type": "block", "card": "debit"}\nSure.'
    sid, _ = _verified(client, ANJALI, "Block my debit card")
    _ask(client, sid, "no")
    llm.replies["what is my balance"] = "@dept deposits\n@lang en\nYou have {acct.1.balance} in {acct.1.last4}."
    when, auth = {}, container.conversation.auth
    real = auth.verified_customer

    def slow_read(session_id):
        when.setdefault("read", time.perf_counter())
        time.sleep(0.3)
        return real(session_id)

    class Masker:
        def mask(self, text, speech):
            when.setdefault("mask", time.perf_counter())
            time.sleep(0.3)
            return text

    monkeypatch.setattr(auth, "verified_customer", slow_read)
    monkeypatch.setattr(container.conversation, "masker", Masker())
    reply = _ask(client, sid, "And what is my balance now")
    assert "9,46,213" in reply["answer"], reply
    assert abs(when["read"] - when["mask"]) < 0.25  # started together
    when.clear()
    _ask(client, sid, "thanks")
    assert "read" not in when  # nothing of theirs is read for small talk
