"""AWS Bedrock LLM (Converse API) - same interface as OpenAICompatibleLLM.

- `json`   : forced tool call whose input schema is the requested JSON schema (reliable structured output)
- `stream` : ConverseStream, bridged from boto3's blocking iterator to async without blocking the event loop
Credentials come from the standard AWS chain (env vars, profile, instance/task role). For customer data use an India-only
model ID: the India geo inference profile (Mumbai + Hyderabad; allow both ap-south-1 and ap-south-2 in IAM). Never an
`apac.` or global profile: those can process requests outside India. (23 Nov 2026: GPT-5.6 Luna and Terra have India
profiles, `in.openai.gpt-5.6-luna` / `in.openai.gpt-5.6-terra`, Mumbai + Hyderabad only.)
- reasoning effort: per call (`UNDERSTAND_REASONING_EFFORT`, `ANSWER_REASONING_EFFORT`; default low) in
  `additionalModelRequestFields` for OpenAI models. Cached prompt tokens (`cacheReadInputTokens`) are kept in `meta`.
Stateless on purpose: our own Postgres holds the conversation (docs/adr/0026-stateless-llm-calls.md).

Hedged requests (18 Dec 2026). Most of a slow reply is Bedrock's wait before the first word: 0.7-2 s usually, 4-9 s at
times, for the very same request (office laptop: Bedrock's own latencyMs within 50-600 ms of ours, no retries, writing a
steady ~350 tokens/s). So both calls are streamed, and if no word has come `hedge_after_s` after sending, the same request
is sent once more. Whichever starts writing first is kept and the other is closed. At most one extra copy per request;
the extra copy's input is billed (its prompt tokens are kept in `meta["hedge_prompt_tokens"]`, so the cost on /calls
counts it). The JSON call streams the tool input; if a model's streamed JSON does not parse, that model is read without
streaming from then on (the whole reply, hedged on time instead: `hedge_after_s` + `_WRITE_S`).
"""

import asyncio
import json as jsonlib
import logging
import os
import threading
import time
from collections.abc import AsyncIterator

from app.adapters.llm import LLMError

logger = logging.getLogger(__name__)

_WRITE_S = 1.0  # a non-streamed JSON reply also includes the writing (0.5-0.8 s at ~350 tokens/s): its hedge waits this much more


class _Attempt:
    """One copy of a streamed request, read on its own thread."""

    def __init__(self, n: int):
        self.n, self.stop, self.stream = n, threading.Event(), None
        self.fresh, self.adapter_retries, self.sdk_retries = False, 0, 0

    def halt(self) -> None:
        """Stop reading and close the connection's stream, so Bedrock stops writing this copy."""
        self.stop.set()
        if self.stream is not None and hasattr(self.stream, "close"):
            try:
                self.stream.close()
            except Exception:  # noqa: BLE001 - already closed or never opened
                pass


def _split(messages: list[dict]) -> tuple[list[dict], list[dict]]:
    system = [{"text": m["content"]} for m in messages if m["role"] == "system"]
    convo = [{"role": m["role"], "content": [{"text": m["content"]}]} for m in messages if m["role"] != "system"]
    return system, convo


def _rejects(error: Exception, field: str) -> bool:
    """A ValidationException about one request field (e.g. GPT-6 Luna and newer Claude models refuse `temperature`)."""
    return field in str(error).lower() and "ValidationException" in type(error).__name__ + str(error)


class BedrockLLM:
    # Models that refused `temperature` / the reasoning field, learned on the first call; later calls skip the failed attempt.
    _no_temperature: set[str] = set()
    _no_reasoning: set[str] = set()

    @staticmethod
    def _temperature_unsupported(model: str) -> bool:
        # Verified on the deployed Luna profile: sending temperature causes a
        # ValidationException and a second round trip on each process's first call.
        return model == "openai.gpt-5.6-luna" or model.endswith(".openai.gpt-5.6-luna")

    def _inference(self, model: str, max_tokens: int | None) -> dict:
        config = {} if model in self._no_temperature or self._temperature_unsupported(model) else {"temperature": 0}
        if max_tokens:
            config["maxTokens"] = max_tokens
        return config

    def _extra(self, model: str, effort: str | None = None) -> dict:
        """Model-specific fields (Converse `additionalModelRequestFields`): how long an OpenAI model reasons before it
        answers. GPT-6 models (Luna, Sol) take `reasoning.effort` and reject a flat `reasoning_effort`; gpt-oss takes the
        flat field (community example, not in AWS's docs). Other models get nothing."""
        effort = (effort or self.reasoning_effort or "").strip().lower()
        if not effort or model in self._no_reasoning or "openai." not in model:
            return {}
        if "gpt-oss" in model:  # low / medium / high only
            return {"additionalModelRequestFields": {"reasoning_effort": effort if effort in ("low", "medium", "high") else "low"}}
        return {"additionalModelRequestFields": {"reasoning": {"effort": effort}}}

    def _effort_sent(self, model: str, effort: str | None) -> str | None:
        fields = self._extra(model, effort).get("additionalModelRequestFields") or {}
        return fields.get("reasoning_effort") or (fields.get("reasoning") or {}).get("effort")

    def _call(self, fn, model: str, max_tokens: int | None, effort: str | None = None, **kwargs):
        """Call converse/converse_stream. A model that rejects temperature or the reasoning field is remembered and the
        call is retried without it (at most once per field)."""
        for attempt in range(3):
            try:
                response = fn(modelId=model, inferenceConfig=self._inference(model, max_tokens), **self._extra(model, effort), **kwargs)
                response["_adapter_retries"] = attempt
                return response
            except Exception as e:
                if model not in self._no_temperature and _rejects(e, "temperature"):
                    self._no_temperature.add(model)
                elif model not in self._no_reasoning and self._extra(model, effort) and _rejects(e, "reasoning"):
                    self._no_reasoning.add(model)
                    logger.warning("bedrock model rejected the reasoning effort; sending none",
                                   extra={"data": {"model": model, "effort": self.reasoning_effort}})
                else:
                    raise
        response = fn(modelId=model, inferenceConfig=self._inference(model, max_tokens), **self._extra(model, effort), **kwargs)
        response["_adapter_retries"] = 3
        return response

    def __init__(self, region: str, timeout_s: float = 20.0, client=None, api_key: str = "", reasoning_effort: str = "low",
                 idle_reset_s: float = 50.0, hedge_after_s: float = 0.0):
        self.reasoning_effort = (reasoning_effort or "").strip().lower()
        self.hedge_after_s = max(0.0, hedge_after_s)  # 0 = never send a second copy (see "Hedged requests" above)
        self._no_stream_json: set[str] = set()  # models whose streamed tool input did not parse: read whole instead
        # A proxy or NAT silently drops a connection that sat idle (AWS: 350 s; office proxies often sooner). The next
        # request sent on it gets no answer and waits the whole read timeout before the retry (live calls f6ce26e4 and
        # 15a3f60f: 22.5 s = 20 s timeout + the retry). So after this long idle, pooled connections are dropped first and
        # the request opens a fresh one (one TLS handshake, a few hundred ms). 0 = never.
        self.idle_reset_s = idle_reset_s
        self._in_flight, self._last_done = 0, time.monotonic()
        self._pool_lock = threading.Lock()
        if client is None:
            import boto3

            if api_key:  # a Bedrock API key: boto3 reads it only from this environment variable
                os.environ["AWS_BEARER_TOKEN_BEDROCK"] = api_key
            from botocore.config import Config

            client = boto3.client("bedrock-runtime", region_name=region,
                                  config=Config(read_timeout=timeout_s, connect_timeout=5,
                                                retries={"max_attempts": 3, "mode": "adaptive"}))
        self._client = client

    def _begin(self) -> bool:
        """Called before every request. Drops idle pooled connections (see __init__); True if it did."""
        with self._pool_lock:
            reset = (self.idle_reset_s > 0 and self._in_flight == 0
                     and time.monotonic() - self._last_done > self.idle_reset_s)
            if reset:
                session = getattr(getattr(self._client, "_endpoint", None), "http_session", None)
                if session is not None and hasattr(session, "close"):
                    session.close()  # urllib3 pools cleared; the next request connects again
                else:
                    reset = False
            self._in_flight += 1
        return reset

    def warm(self) -> None:
        """A call has started: if the pooled connection has been idle past idle_reset_s (it would be dropped before the
        first question anyway), open a fresh one now, while the greeting plays, instead of on the caller's first turn
        (a TLS handshake through the office proxy: 0.5-1 s). A tiny listing request: no model, no tokens, no cost; any
        answer, even "access denied", leaves the connection open. Blocking: call it from a thread."""
        if not self._begin():
            self._end()
            return
        try:
            self._client.list_async_invokes(maxResults=1)
        except Exception:  # noqa: BLE001 - only the connection matters
            pass
        finally:
            self._end()

    def _end(self) -> None:
        with self._pool_lock:
            self._in_flight = max(0, self._in_flight - 1)
            self._last_done = time.monotonic()

    def _launch(self, attempts: list[_Attempt], loop, queue: asyncio.Queue, model: str, max_tokens: int | None,
                effort: str | None, request: dict) -> None:
        """Send one more copy of a streamed request; its events reach `queue` tagged with the copy's number."""
        a = _Attempt(len(attempts))
        attempts.append(a)
        a.fresh = self._begin()

        def put(item) -> None:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, item)
            except RuntimeError:  # the event loop has closed (shutdown): nobody is waiting
                pass

        def worker() -> None:
            try:
                response = self._call(self._client.converse_stream, model, max_tokens, effort, **request)
                a.adapter_retries = response.get("_adapter_retries", 0)
                a.sdk_retries = response.get("ResponseMetadata", {}).get("RetryAttempts", 0)
                a.stream = response["stream"]
                if a.stop.is_set():  # the other copy won while this one waited for Bedrock
                    a.halt()
                    return
                for event in a.stream:
                    if a.stop.is_set():
                        break
                    put((a.n, "event", event))
            except Exception as e:  # surfaced by _race (ignored there if this copy lost)
                put((a.n, "error", e))
            finally:
                if a.stop.is_set():
                    a.halt()
                self._end()
                put((a.n, "end", None))

        threading.Thread(target=worker, daemon=True, name="bedrock-stream").start()

    async def _race(self, model: str, max_tokens: int | None, effort: str | None, meta: dict,
                    request: dict) -> AsyncIterator[dict]:
        """ConverseStream events of one request, hedged: if Bedrock has sent nothing after `hedge_after_s`, a second copy
        is sent, the first copy to send an event is kept and the other is closed. An error before any output fails the
        request only once every copy has failed (a copy that already won fails it at once)."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        attempts: list[_Attempt] = []
        start = time.perf_counter()
        self._launch(attempts, loop, queue, model, max_tokens, effort, request)
        winner: int | None = None
        ended: set[int] = set()
        errors: dict[int, Exception] = {}
        try:
            while True:
                wait = None
                if winner is None and len(attempts) == 1 and self.hedge_after_s > 0:
                    wait = max(0.0, self.hedge_after_s - (time.perf_counter() - start))
                try:
                    n, kind, value = await asyncio.wait_for(queue.get(), wait)
                except asyncio.TimeoutError:
                    meta["hedged"] = True
                    logger.info("bedrock slow to start: second copy sent",
                                extra={"data": {"model": model, "after_ms": round((time.perf_counter() - start) * 1000)}})
                    self._launch(attempts, loop, queue, model, max_tokens, effort, request)
                    continue
                if winner is not None and n != winner:
                    continue  # what is left of the copy that lost
                if kind == "event":
                    if winner is None:
                        if "messageStart" in value:  # may come before the model starts: not a sign it is writing
                            continue
                        winner = n
                        for a in attempts:
                            if a.n != n:
                                a.halt()
                        meta["hedge_winner"] = n if len(attempts) > 1 else None
                    yield value
                elif kind == "error":
                    errors[n] = value
                    if winner == n:
                        raise value
                else:
                    ended.add(n)
                    if winner == n or (winner is None and len(ended) == len(attempts)):
                        if errors:
                            raise errors.get(winner, next(iter(errors.values())))
                        break
        finally:
            for a in attempts:
                a.halt()
            kept = attempts[winner if winner is not None else 0]
            meta.update(fresh_connection=any(a.fresh for a in attempts), adapter_retries=kept.adapter_retries,
                        sdk_retries=kept.sdk_retries, retries=kept.adapter_retries + kept.sdk_retries)

    async def json(self, model: str, system: str, user: str, schema: dict, max_tokens: int | None = None,
                   effort: str | None = None) -> tuple[dict, dict]:
        request = dict(system=[{"text": system}], messages=[{"role": "user", "content": [{"text": user}]}],
                       toolConfig={"tools": [{"toolSpec": {"name": "output", "description": "Return the result",
                                                           "inputSchema": {"json": schema}}}],
                                   "toolChoice": {"tool": {"name": "output"}}})
        if model not in self._no_stream_json:
            data, meta = await self._json_streamed(model, max_tokens, effort, request)
            if data is not None:
                return data, meta
            self._no_stream_json.add(model)
            logger.warning("bedrock streamed JSON did not parse: this model is read whole from now on",
                           extra={"data": {"model": model}})
        return await self._json_whole(model, max_tokens, effort, request)

    def _json_meta(self, model: str, effort: str | None, start: float, usage: dict, metrics: dict, meta: dict) -> dict:
        meta.update(model=model, latency_ms=round((time.perf_counter() - start) * 1000),
                    prompt_tokens=_all_input(usage), completion_tokens=usage.get("outputTokens", 0),
                    cache_read_tokens=usage.get("cacheReadInputTokens", 0), effort=self._effort_sent(model, effort),
                    cache_write_tokens=usage.get("cacheWriteInputTokens", 0), server_latency_ms=metrics.get("latencyMs"))
        if meta.get("hedged"):
            meta["hedge_prompt_tokens"] = meta["prompt_tokens"]  # the other copy's input: billed too (assumed the same)
        return meta

    async def _json_streamed(self, model: str, max_tokens: int | None, effort: str | None,
                             request: dict) -> tuple[dict | None, dict]:
        """The forced tool call, streamed: its input JSON arrives in pieces. (None, meta) if it does not parse."""
        start = time.perf_counter()
        meta: dict = {"ttft_ms": None, "streamed": True}
        parts: list[str] = []
        usage, metrics = {}, {}
        events = self._race(model, max_tokens, effort, meta, request)
        try:
            async for event in events:
                if "contentBlockDelta" in event:
                    piece = (event["contentBlockDelta"]["delta"].get("toolUse") or {}).get("input")
                    if piece:
                        if meta["ttft_ms"] is None:
                            meta["ttft_ms"] = round((time.perf_counter() - start) * 1000)
                        parts.append(piece)
                elif "metadata" in event:
                    usage = event["metadata"].get("usage", {})
                    metrics = event["metadata"].get("metrics", {})
        finally:
            await events.aclose()
        self._json_meta(model, effort, start, usage, metrics, meta)
        try:
            data = jsonlib.loads("".join(parts))
        except ValueError:
            return None, meta
        return (data, meta) if isinstance(data, dict) else (None, meta)

    async def _json_whole(self, model: str, max_tokens: int | None, effort: str | None, request: dict) -> tuple[dict, dict]:
        """The forced tool call, not streamed. Hedged on time: no reply after `hedge_after_s` + `_WRITE_S` = a second
        copy, and the first good reply is kept. The other copy can't be stopped (it is billed whole)."""
        start = time.perf_counter()
        meta: dict = {"streamed": False}

        def one() -> dict:
            fresh = self._begin()
            try:
                response = self._call(self._client.converse, model, max_tokens, effort, **request)
                response["_fresh"] = fresh
                return response
            finally:
                self._end()

        tasks = [asyncio.ensure_future(asyncio.to_thread(one))]
        if self.hedge_after_s > 0:
            done, _ = await asyncio.wait(tasks, timeout=self.hedge_after_s + _WRITE_S)
            if not done:
                meta["hedged"] = True
                logger.info("bedrock slow to reply: second copy sent", extra={"data": {"model": model}})
                tasks.append(asyncio.ensure_future(asyncio.to_thread(one)))
        pending, error, response = set(tasks), None, None
        while pending and response is None:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if t.exception() is None and response is None:
                    response = t.result()
                    if len(tasks) > 1:
                        meta["hedge_winner"] = tasks.index(t)
                elif t.exception() is not None:
                    error = error or t.exception()
        for t in pending:  # the copy that lost finishes on its own; its result or error is dropped
            t.add_done_callback(lambda f: f.cancelled() or f.exception())
        if response is None:
            raise error
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                sdk_retries = response.get("ResponseMetadata", {}).get("RetryAttempts", 0)
                adapter_retries = response.get("_adapter_retries", 0)
                meta.update(adapter_retries=adapter_retries, sdk_retries=sdk_retries, retries=sdk_retries + adapter_retries,
                            fresh_connection=response.get("_fresh", False))
                self._json_meta(model, effort, start, response.get("usage", {}), response.get("metrics", {}), meta)
                return block["toolUse"]["input"], meta
        raise LLMError(f"{model} returned no structured output")

    async def stream(self, model: str, messages: list[dict], meta: dict, max_tokens: int | None = None,
                     effort: str | None = None) -> AsyncIterator[str]:
        system, convo = _split(messages)
        start = time.perf_counter()
        meta.update(model=model, ttft_ms=None, prompt_tokens=0, completion_tokens=0, cache_read_tokens=0, retries=0,
                    effort=self._effort_sent(model, effort))
        events = self._race(model, max_tokens, effort, meta, dict(system=system, messages=convo))
        try:
            async for event in events:
                if "contentBlockDelta" in event:
                    text = event["contentBlockDelta"]["delta"].get("text")
                    if text:
                        if meta["ttft_ms"] is None:
                            meta["ttft_ms"] = round((time.perf_counter() - start) * 1000)
                        yield text
                elif "metadata" in event:
                    usage = event["metadata"].get("usage", {})
                    meta["prompt_tokens"] = _all_input(usage)
                    meta["completion_tokens"] = usage.get("outputTokens", 0)
                    meta["cache_read_tokens"] = usage.get("cacheReadInputTokens", 0)
                    if meta.get("hedged"):
                        meta["hedge_prompt_tokens"] = meta["prompt_tokens"]
        except LLMError:
            raise
        except Exception as e:  # noqa: BLE001
            raise LLMError(f"Bedrock stream failed: {e}") from e
        finally:
            await events.aclose()  # consumer stopped early (e.g. caller interrupted): every copy is closed
            meta["latency_ms"] = round((time.perf_counter() - start) * 1000)

    async def close(self) -> None:
        pass


def _all_input(usage: dict) -> int:
    """Every input token, cached or not, as OpenAI's prompt_tokens counts them. Bedrock's inputTokens leaves out the
    cache reads and writes (reported on their own), so the cost step's "prompt minus cached" went negative."""
    return usage.get("inputTokens", 0) + usage.get("cacheReadInputTokens", 0) + usage.get("cacheWriteInputTokens", 0)
