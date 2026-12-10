"""Early understanding (conversation.prepare): read while the caller pauses, used only for an identical input."""

import asyncio

import pytest


@pytest.fixture
def spy(container):
    calls: list[str] = []
    real = container.conversation.llm.json

    async def wrapped(model, system, user, *a, **k):
        calls.append(user)
        return await real(model, system, user, *a, **k)

    container.conversation.llm.json = wrapped
    yield calls
    container.conversation.llm.json = real
    container.conversation._drop_early(None)  # nothing left running for the next test
    for _, task, _ in container.conversation._early.values():
        task.cancel()
    container.conversation._early.clear()


def _session(client) -> str:
    return client.post("/api/v1/sessions", json={}).json()["id"]


async def test_same_words_use_the_early_reading_and_give_the_same_reply(client, container, spy):
    question = "What is the minimum balance for a savings account?"
    plain = await container.conversation.ask(question, _session(client))
    without = len(spy)

    spy.clear()
    sid = _session(client)
    await container.conversation.prepare(question, sid)
    await asyncio.sleep(0.05)
    assert len(spy) == 1  # read while the caller paused
    reply = await container.conversation.ask(question, sid)
    assert len(spy) == without  # the turn did not ask again: one reading in all, as without
    assert (reply.answer, reply.outcome, reply.route) == (plain.answer, plain.outcome, plain.route)
    metrics = client.get(f"/api/v1/calls/{sid}").json()["metrics"]
    assert metrics["turns"][-1]["early_understanding"] is True  # shown on the call's Speed & cost tab
    assert metrics["summary"]["early_understanding"] == 1


async def test_different_words_are_read_again_and_the_early_reading_is_dropped(client, container, spy):
    sid = _session(client)
    await container.conversation.prepare("What is the minimum balance", sid)
    spy.clear()
    full = "What is the minimum balance for a savings account?"
    reply = await container.conversation.ask(full, sid)
    assert full in spy[-1]  # understood again, from the words actually said
    plain = await container.conversation.ask(full, _session(client))
    assert reply.answer == plain.answer
    assert sid not in container.conversation._early


async def test_empty_text_drops_it_and_codes_are_never_read_early(client, container, spy):
    sid = _session(client)
    await container.conversation.prepare("What is the FD rate?", sid)
    await container.conversation.prepare("", sid)
    assert sid not in container.conversation._early
    spy.clear()
    await container.conversation.prepare("4 5 2 1 9 0", sid)  # a keypad-style code: never sent to the LLM
    assert not spy and sid not in container.conversation._early


async def test_switched_off_it_does_nothing(client, container, spy):
    sid = _session(client)
    container.conversation.s.early_understanding = False
    try:
        await container.conversation.prepare("What is the FD rate?", sid)
    finally:
        container.conversation.s.early_understanding = True
    assert not spy and sid not in container.conversation._early
