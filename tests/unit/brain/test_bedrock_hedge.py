"""Hedged Bedrock requests (adapters/bedrock.py): no first word after `hedge_after_s` = the same request is sent once
more, the first copy to start writing is kept and the other is closed. Office laptop, 18 Dec 2026: Bedrock's wait before
the first word was 0.7-2 s usually and 4-9 s at times, for the same request."""

import threading
import time

import pytest

from app.adapters.bedrock import BedrockLLM
from app.adapters.llm import LLMError
from app.services.call_metrics import call_metrics

JSON_EVENTS = [{"messageStart": {"role": "assistant"}},
               {"contentBlockStart": {"start": {"toolUse": {"name": "output"}}}},
               {"contentBlockDelta": {"delta": {"toolUse": {"input": '{"intent": '}}}},
               {"contentBlockDelta": {"delta": {"toolUse": {"input": '"general"}'}}}},
               {"metadata": {"usage": {"inputTokens": 4000, "outputTokens": 250}, "metrics": {"latencyMs": 700}}}]
TEXT_EVENTS = [{"messageStart": {"role": "assistant"}},
               {"contentBlockDelta": {"delta": {"text": "FD rates are "}}},
               {"contentBlockDelta": {"delta": {"text": "7.25% [1]."}}},
               {"metadata": {"usage": {"inputTokens": 3000, "outputTokens": 120}}}]


class Stuck:
    """A stream Bedrock has opened but not started writing (its queue): nothing comes until it is closed."""

    def __init__(self):
        self.closed = threading.Event()

    def __iter__(self):
        yield {"messageStart": {"role": "assistant"}}  # not a sign of writing: must not win the race
        self.closed.wait(5)

    def close(self):
        self.closed.set()


class Client:
    """Copy 1 is stuck (or fails) unless `slow` is False; later copies answer at once."""

    def __init__(self, slow=True, first_error=None, events=JSON_EVENTS):
        self.slow, self.first_error, self.events = slow, first_error, events
        self.calls, self.stuck, self.lock = 0, Stuck(), threading.Lock()

    def converse_stream(self, **kw):
        with self.lock:
            self.calls += 1
            n = self.calls
        if n == 1 and self.first_error:
            raise self.first_error
        if n == 1 and self.slow:
            return {"stream": self.stuck}
        return {"stream": iter(self.events)}


async def _text(llm, meta):
    return "".join([t async for t in llm.stream("m", [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}], meta)])


async def test_a_slow_start_sends_a_second_copy_and_keeps_the_first_to_write():
    client = Client()
    llm = BedrockLLM("ap-south-1", client=client, hedge_after_s=0.05)
    data, meta = await llm.json("m", "s", "u", {"type": "object"})
    assert data == {"intent": "general"} and client.calls == 2
    assert meta["hedged"] is True and meta["hedge_winner"] == 1 and meta["streamed"] is True
    assert meta["hedge_prompt_tokens"] == meta["prompt_tokens"] == 4000  # the other copy's input is billed too
    assert client.stuck.closed.wait(1)  # the losing copy was closed: Bedrock stops working on it


async def test_the_answer_stream_is_hedged_too():
    client = Client(events=TEXT_EVENTS)
    llm = BedrockLLM("ap-south-1", client=client, hedge_after_s=0.05)
    meta = {}
    assert await _text(llm, meta) == "FD rates are 7.25% [1]."
    assert meta["hedged"] is True and meta["completion_tokens"] == 120 and meta["hedge_prompt_tokens"] == 3000
    assert client.stuck.closed.wait(1)


@pytest.mark.parametrize("hedge_after_s", [0.0, 5.0])
async def test_no_second_copy_when_off_or_when_the_first_starts_in_time(hedge_after_s):
    client = Client(slow=False)
    llm = BedrockLLM("ap-south-1", client=client, hedge_after_s=hedge_after_s)
    data, meta = await llm.json("m", "s", "u", {"type": "object"})
    assert data == {"intent": "general"} and client.calls == 1
    assert "hedged" not in meta and "hedge_prompt_tokens" not in meta and meta["ttft_ms"] is not None


async def test_an_error_before_the_hedge_fails_at_once_without_a_second_copy():
    client = Client(first_error=RuntimeError("AccessDeniedException"))
    llm = BedrockLLM("ap-south-1", client=client, hedge_after_s=0.5)
    start = time.perf_counter()
    with pytest.raises(RuntimeError, match="AccessDenied"):
        await llm.json("m", "s", "u", {"type": "object"})
    assert client.calls == 1 and time.perf_counter() - start < 0.4
    with pytest.raises(LLMError):  # the answer stream reports it as an LLM error, as before
        await _text(BedrockLLM("ap-south-1", client=Client(first_error=RuntimeError("boom")), hedge_after_s=0.5), {})


async def test_when_the_first_copy_fails_after_the_hedge_the_second_still_answers():
    class Late(Client):
        def converse_stream(self, **kw):
            response = super().converse_stream(**kw)
            if response["stream"] is self.stuck:
                time.sleep(0.15)  # fails after the second copy went out
                raise RuntimeError("ServiceUnavailableException")
            return response

    client = Late()
    data, meta = await BedrockLLM("ap-south-1", client=client, hedge_after_s=0.05).json("m", "s", "u", {"type": "object"})
    assert data == {"intent": "general"} and meta["hedged"] is True and client.calls == 2


async def test_unreadable_streamed_json_falls_back_to_the_whole_reply_and_is_remembered():
    """A Bedrock forum report (gpt-oss): streamed tool input came back cut. Then that model is read whole."""
    class Broken(Client):
        whole = 0

        def converse(self, **kw):
            self.whole += 1
            return {"output": {"message": {"content": [{"toolUse": {"input": {"intent": "general"}}}]}},
                    "usage": {"inputTokens": 10, "outputTokens": 3}}

    broken_events = [{"contentBlockDelta": {"delta": {"toolUse": {"input": '{"intent": "gen'}}}}]
    client = Broken(slow=False, events=broken_events)
    llm = BedrockLLM("ap-south-1", client=client, hedge_after_s=0.05)
    data, meta = await llm.json("m", "s", "u", {"type": "object"})
    assert data == {"intent": "general"} and meta["streamed"] is False and client.whole == 1
    await llm.json("m", "s", "u", {"type": "object"})
    assert client.calls == 1 and client.whole == 2  # no second try at streaming this model


async def test_the_whole_reply_is_hedged_on_time():
    class Whole:
        def __init__(self):
            self.calls, self.lock = 0, threading.Lock()

        def converse(self, **kw):
            with self.lock:
                self.calls += 1
                n = self.calls
            if n == 1:
                time.sleep(0.6)
            return {"output": {"message": {"content": [{"toolUse": {"input": {"copy": n}}}]}},
                    "usage": {"inputTokens": 10, "outputTokens": 3}}

    import app.adapters.bedrock as bedrock

    client = Whole()
    llm = BedrockLLM("ap-south-1", client=client, hedge_after_s=0.05)
    llm._no_stream_json.add("m")
    old, bedrock._WRITE_S = bedrock._WRITE_S, 0.05
    try:
        data, meta = await llm.json("m", "s", "u", {"type": "object"})
    finally:
        bedrock._WRITE_S = old
    assert data == {"copy": 2} and meta["hedged"] is True and meta["hedge_winner"] == 1
    assert meta["hedge_prompt_tokens"] == 10


def test_the_call_record_counts_hedges_and_their_input():
    turns = [{"id": "t1", "data": {"understand_llm": {"prompt_tokens": 4000, "completion_tokens": 250, "hedged": True,
                                                      "hedge_prompt_tokens": 4000},
                                   "answer_llm": {"prompt_tokens": 3000, "completion_tokens": 120}}}]
    summary = call_metrics(turns, [], {"llm_input_per_m": 10, "llm_output_per_m": 50})["summary"]
    assert summary["hedged"] == 1 and summary["tokens"]["prompt_tokens"] == 11000
