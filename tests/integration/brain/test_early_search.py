"""conversation.prepare: the early search and PII check, started while the caller pauses, used only for the same words."""

import pytest


@pytest.fixture
def conversation(container):
    yield container.conversation
    for sid in list(container.conversation._prepared):
        container.conversation._drop_prepared(sid)


def _session(client) -> str:
    return client.post("/api/v1/sessions", json={}).json()["id"]


async def test_the_same_words_adopt_the_early_search_and_give_the_same_reply(client, conversation):
    question = "What is the minimum balance for a savings account?"
    plain = await conversation.ask(question, _session(client))
    sid = _session(client)
    await conversation.prepare(question, sid)
    reply = await conversation.ask(question, sid)
    assert (reply.answer, reply.outcome) == (plain.answer, plain.outcome)
    assert client.get(f"/api/v1/traces/{reply.trace_id}").json()["data"]["timings"].get("prepared") is True


async def test_other_words_start_again(client, conversation):
    sid = _session(client)
    await conversation.prepare("What is the minimum balance", sid)
    reply = await conversation.ask("What is the minimum balance for a savings account?", sid)
    assert "prepared" not in client.get(f"/api/v1/traces/{reply.trace_id}").json()["data"]["timings"]
    assert sid not in conversation._prepared


async def test_empty_text_drops_it_and_codes_are_never_prepared(client, conversation):
    sid = _session(client)
    await conversation.prepare("What is the FD rate?", sid)
    assert sid in conversation._prepared
    await conversation.prepare("", sid)  # the caller spoke again
    assert sid not in conversation._prepared
    await conversation.prepare("4 5 2 1 9 0", sid)  # a keypad-style code
    assert sid not in conversation._prepared
