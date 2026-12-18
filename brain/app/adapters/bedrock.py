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
"""

import asyncio
import logging
import os
import threading
import time
from collections.abc import AsyncIterator

from app.adapters.llm import LLMError

logger = logging.getLogger(__name__)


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
                 idle_reset_s: float = 50.0):
        self.reasoning_effort = (reasoning_effort or "").strip().lower()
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

    async def json(self, model: str, system: str, user: str, schema: dict, max_tokens: int | None = None,
                   effort: str | None = None) -> tuple[dict, dict]:
        start = time.perf_counter()
        fresh = self._begin()
        try:
            response = await asyncio.to_thread(
                self._call,
                self._client.converse,
                model,
                max_tokens,
                effort,
                system=[{"text": system}],
                messages=[{"role": "user", "content": [{"text": user}]}],
                toolConfig={"tools": [{"toolSpec": {"name": "output", "description": "Return the result",
                                                    "inputSchema": {"json": schema}}}],
                            "toolChoice": {"tool": {"name": "output"}}},
            )
        finally:
            self._end()
        for block in response["output"]["message"]["content"]:
            if "toolUse" in block:
                usage = response.get("usage", {})
                sdk_retries = response.get("ResponseMetadata", {}).get("RetryAttempts", 0)
                adapter_retries = response.get("_adapter_retries", 0)
                return block["toolUse"]["input"], {
                    "model": model, "latency_ms": round((time.perf_counter() - start) * 1000),
                    "prompt_tokens": _all_input(usage), "completion_tokens": usage.get("outputTokens", 0),
                    "cache_read_tokens": usage.get("cacheReadInputTokens", 0), "effort": self._effort_sent(model, effort),
                    "cache_write_tokens": usage.get("cacheWriteInputTokens", 0),
                    "server_latency_ms": response.get("metrics", {}).get("latencyMs"),
                    "adapter_retries": adapter_retries, "sdk_retries": sdk_retries,
                    "retries": sdk_retries + adapter_retries, "fresh_connection": fresh}
        raise LLMError(f"{model} returned no structured output")

    async def stream(self, model: str, messages: list[dict], meta: dict, max_tokens: int | None = None,
                     effort: str | None = None) -> AsyncIterator[str]:
        system, convo = _split(messages)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        stop = threading.Event()
        start = time.perf_counter()
        meta.update(model=model, ttft_ms=None, prompt_tokens=0, completion_tokens=0, cache_read_tokens=0, retries=0,
                    effort=self._effort_sent(model, effort))

        meta["fresh_connection"] = self._begin()

        def worker():
            try:
                response = self._call(self._client.converse_stream, model, max_tokens, effort, system=system, messages=convo)
                for event in response["stream"]:
                    if stop.is_set():
                        break
                    if "contentBlockDelta" in event:
                        text = event["contentBlockDelta"]["delta"].get("text")
                        if text:
                            loop.call_soon_threadsafe(queue.put_nowait, ("text", text))
                    elif "metadata" in event:
                        loop.call_soon_threadsafe(queue.put_nowait, ("usage", event["metadata"].get("usage", {})))
            except Exception as e:  # surfaced to the consumer below
                loop.call_soon_threadsafe(queue.put_nowait, ("error", e))
            finally:
                self._end()
                loop.call_soon_threadsafe(queue.put_nowait, ("end", None))

        threading.Thread(target=worker, daemon=True, name="bedrock-stream").start()
        try:
            while True:
                kind, value = await queue.get()
                if kind == "text":
                    if meta["ttft_ms"] is None:
                        meta["ttft_ms"] = round((time.perf_counter() - start) * 1000)
                    yield value
                elif kind == "usage":
                    meta["prompt_tokens"] = _all_input(value)
                    meta["completion_tokens"] = value.get("outputTokens", 0)
                    meta["cache_read_tokens"] = value.get("cacheReadInputTokens", 0)
                elif kind == "error":
                    raise LLMError(f"Bedrock stream failed: {value}") from value
                else:
                    break
        finally:
            stop.set()  # consumer stopped early (e.g. caller interrupted): end the background read
            meta["latency_ms"] = round((time.perf_counter() - start) * 1000)

    async def close(self) -> None:
        pass


def _all_input(usage: dict) -> int:
    """Every input token, cached or not, as OpenAI's prompt_tokens counts them. Bedrock's inputTokens leaves out the
    cache reads and writes (reported on their own), so the cost step's "prompt minus cached" went negative."""
    return usage.get("inputTokens", 0) + usage.get("cacheReadInputTokens", 0) + usage.get("cacheWriteInputTokens", 0)
