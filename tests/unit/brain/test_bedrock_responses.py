"""Streamed replies through Bedrock's Responses API (adapters/bedrock.py, 22 Dec 2026). Office A2, 21 Dec: the first call
of every turn had 0 cached tokens on ConverseStream; for GPT-5.6 a shared prefix is reused only with an explicit
breakpoint, which only the Responses API accepts. Bedrock is faked with httpx's MockTransport: no network, no cost."""

import asyncio
import json

import httpx
import pytest

from app.adapters.bedrock import BedrockLLM, responses_body, responses_events

pytestmark = [pytest.mark.unit, pytest.mark.brain]

MODEL = "in.openai.gpt-5.6-luna"
MESSAGES = [{"role": "system", "content": "You are Vaani."}, {"role": "user", "content": "FD rate?"},
            {"role": "assistant", "content": "@dept deposits\n@do kb_search"}, {"role": "user", "content": "Result: 7.6%"}]


def sse(*events: dict) -> bytes:
    return b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)


REPLY = sse({"type": "response.created", "response": {}},
            {"type": "response.output_text.delta", "delta": "The rate "},
            {"type": "response.output_text.delta", "delta": "is 7.60%."},
            {"type": "response.completed", "response": {"usage": {
                "input_tokens": 3400, "output_tokens": 20,
                "input_tokens_details": {"cached_tokens": 3072, "cache_write_tokens": 0}}}})


class Converse:
    def __init__(self):
        self.calls = 0

    def converse_stream(self, **kw):
        self.calls += 1
        return {"stream": iter([{"contentBlockDelta": {"delta": {"text": "from converse"}}},
                                {"metadata": {"usage": {"inputTokens": 3000, "outputTokens": 3}}}])}


def llm(handler, converse=None, **kw) -> BedrockLLM:
    return BedrockLLM("ap-south-1", client=converse or Converse(), api_key="test-key", stream_api="responses",
                      http=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


async def _read(model: BedrockLLM, messages=MESSAGES) -> tuple[str, dict]:
    meta: dict = {}
    text = "".join([t async for t in model.stream(MODEL, messages, meta, effort="low")])
    return text, meta


def test_the_system_message_carries_the_cache_breakpoint_and_nothing_is_stored():
    body = responses_body(MODEL, MESSAGES, 200, "low")
    first = body["input"][0]
    assert first["role"] == "developer" and first["content"][0]["prompt_cache_breakpoint"] == {"mode": "explicit"}
    assert [m["role"] for m in body["input"]] == ["developer", "user", "assistant", "user"]
    assert body["input"][2]["content"][0]["type"] == "output_text"
    assert body["store"] is False and body["stream"] is True and body["reasoning"] == {"effort": "low"}
    assert body["prompt_cache_options"] == {"mode": "implicit"} and body["max_output_tokens"] == 200
    other = responses_body(MODEL, [MESSAGES[0], {"role": "user", "content": "something else"}], None, None)
    assert other["prompt_cache_key"] == body["prompt_cache_key"]  # same instructions, same key
    assert responses_body(MODEL, MESSAGES, None, None, "explicit")["prompt_cache_options"] == {"mode": "explicit"}


def test_events_become_text_and_usage_with_the_cache_split_out():
    accepted, *events = responses_events(REPLY.decode().splitlines())
    assert "messageStart" in accepted  # Bedrock has the request: not a sign that the model is writing
    assert [e["contentBlockDelta"]["delta"]["text"] for e in events[:2]] == ["The rate ", "is 7.60%."]
    assert events[2]["metadata"]["usage"] == {"inputTokens": 328, "outputTokens": 20, "reasoningTokens": None,
                                              "cacheReadInputTokens": 3072,
                                              "cacheWriteInputTokens": 0}


def test_a_streamed_reply_reports_its_cached_tokens():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"] = str(request.url), request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=REPLY, headers={"content-type": "text/event-stream"})

    text, meta = asyncio.run(_read(llm(handler)))
    assert text == "The rate is 7.60%."
    assert seen["url"] == "https://bedrock-runtime.ap-south-1.amazonaws.com/openai/v1/responses"
    assert seen["auth"] == "Bearer test-key" and seen["body"]["model"] == MODEL
    assert meta["prompt_tokens"] == 3400 and meta["cache_read_tokens"] == 3072 and meta["api"] == "responses"


def test_a_refused_request_falls_back_to_converse_for_good():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, json={"message": "unsupported field"})

    converse = Converse()
    model = llm(handler, converse)
    text, meta = asyncio.run(_read(model))
    assert text == "from converse" and model.stream_api == "converse" and meta["api"] == "converse"
    asyncio.run(_read(model))
    assert calls["n"] == 1 and converse.calls == 2  # not tried again in this process


def test_a_busy_service_is_retried_before_any_word():
    answers = [httpx.Response(503, text="busy"), httpx.Response(200, content=REPLY)]

    text, meta = asyncio.run(_read(llm(lambda request: answers.pop(0))))
    assert text == "The rate is 7.60%." and meta["retries"] == 1


def test_converse_stays_the_default_when_asked():
    converse = Converse()
    model = BedrockLLM("ap-south-1", client=converse, api_key="k", stream_api="converse",
                       http=httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail("no Responses call"))))
    text, meta = asyncio.run(_read(model))
    assert text == "from converse" and meta["api"] == "converse"


THOUGHT = sse({"type": "response.reasoning_summary_text.delta", "delta": "The caller asks a rate; "},
              {"type": "response.reasoning_summary_text.delta", "delta": "the passage has it."},
              {"type": "response.output_text.delta", "delta": "The rate is 7.60%."},
              {"type": "response.completed", "response": {"usage": {"input_tokens": 10, "output_tokens": 30}}})


def test_the_reasoning_summary_is_asked_for_kept_on_the_record_and_never_said():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=THOUGHT)

    text, meta = asyncio.run(_read(llm(handler, reasoning_summary="auto")))
    assert seen["body"]["reasoning"] == {"effort": "low", "summary": "auto"}
    assert text == "The rate is 7.60%." and meta["reasoning"] == "The caller asks a rate; the passage has it."
    assert meta["ttft_ms"] is not None  # the first word, not the first reasoning token


def test_no_reasoning_summary_unless_switched_on():
    assert "summary" not in responses_body(MODEL, MESSAGES, None, "low")["reasoning"]
    assert llm(lambda r: httpx.Response(200, content=REPLY), reasoning_summary="bogus").reasoning_summary == ""


def test_a_refused_summary_is_dropped_not_the_route():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if "summary" in bodies[-1].get("reasoning", {}):
            return httpx.Response(400, json={"message": "reasoning.summary is not supported for this model"})
        return httpx.Response(200, content=REPLY)

    model = llm(handler, reasoning_summary="auto")
    text, meta = asyncio.run(_read(model))
    assert text == "The rate is 7.60%." and meta["api"] == "responses" and model.stream_api == "responses"
    assert model.reasoning_summary == "" and len(bodies) == 2


def test_a_reply_cut_at_the_length_limit_keeps_its_words_and_its_cost():
    """`response.incomplete` was skipped, so a cut reply counted as free (office D15, 24 Dec)."""
    cut = sse({"type": "response.created", "response": {}}, {"type": "response.output_text.delta", "delta": "Half"},
              {"type": "response.incomplete", "response": {"usage": {
                  "input_tokens": 3400, "output_tokens": 1500, "output_tokens_details": {"reasoning_tokens": 150}}}})
    text, meta = asyncio.run(_read(llm(lambda r: httpx.Response(200, content=cut))))
    assert text == "Half" and meta["stopped"] == "length"
    assert (meta["completion_tokens"], meta["reasoning_tokens"], meta["prompt_tokens"]) == (1500, 150, 3400)
    assert meta["accepted_ms"] <= meta["ttft_ms"]
