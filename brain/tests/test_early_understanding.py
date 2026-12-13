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


# ───────── TURN_COMPLETION=llm: the same understanding call says whether the caller finished ─────────

VOICE = {"engine": "pipecat", "input": "speech"}


@pytest.fixture
def judged(container):
    container.conversation.s.turn_completion = "llm"
    yield container
    container.conversation.s.turn_completion = "off"


async def _kinds(conversation, text, sid, timings):
    events = [e async for e in conversation.turn(text, sid, extra_timings=dict(timings))]
    return [e.kind for e in events], events


async def test_with_the_check_off_the_understanding_prompt_is_unchanged(client, container):
    seen = []
    real = container.conversation.llm.json

    async def wrapped(model, system, user, schema, *a, **k):
        seen.append((system, schema))
        return await real(model, system, user, schema, *a, **k)

    container.conversation.llm.json = wrapped
    try:
        await _kinds(container.conversation, "What is the minimum balance for a savings account?", _session(client), VOICE)
    finally:
        container.conversation.llm.json = real
    system, schema = seen[0]
    assert "turn_complete" not in system and "turn_complete" not in schema["properties"]


async def test_unfinished_words_say_nothing_and_save_nothing(client, judged, spy):
    sid = _session(client)
    kinds, _ = await _kinds(judged.conversation, "I want to know about", sid, VOICE)
    assert kinds == ["incomplete"]  # nothing said
    assert client.get(f"/api/v1/calls/{sid}").json()["turns"] == []  # nothing recorded as a turn
    calls = len(spy)
    kinds, events = await _kinds(judged.conversation, "I want to know about", sid, {**VOICE, "turn_final": True})
    assert "done" in kinds and len(spy) == calls  # the wait ran out: answered from the same reading, no second call


async def test_finished_words_are_answered_as_usual(client, judged):
    kinds, _ = await _kinds(judged.conversation, "What is the minimum balance for a savings account?", _session(client), VOICE)
    assert "incomplete" not in kinds and kinds[-1] == "done"


async def test_text_chat_is_never_held(client, judged):
    kinds, _ = await _kinds(judged.conversation, "I want to know about", _session(client), {"input": "text"})
    assert "incomplete" not in kinds and kinds[-1] == "done"


async def test_the_early_reading_reports_its_verdict(client, judged, spy):
    assert await judged.conversation.prepare("I want to know about", _session(client)) == {"complete": False}
    assert await judged.conversation.prepare("What is the minimum balance for a savings account?",
                                             _session(client)) == {"complete": True}


async def test_one_call_can_ask_for_the_check_with_it_off_brain_wide(client, container, spy):
    """The voice test compares engines side by side: one Pipecat call asks for the check (its timings and its
    prepare say so); calls that don't ask are unchanged."""
    assert container.conversation.s.turn_completion == "off"
    asked = {**VOICE, "turn_completion": "llm"}
    kinds, _ = await _kinds(container.conversation, "I want to know about", _session(client), asked)
    assert kinds == ["incomplete"]
    kinds, _ = await _kinds(container.conversation, "I want to know about", _session(client), VOICE)
    assert "incomplete" not in kinds and kinds[-1] == "done"
    assert await container.conversation.prepare("I want to know about", _session(client), judge=True) == {"complete": False}
    assert await container.conversation.prepare("I want to know about", _session(client)) is None
