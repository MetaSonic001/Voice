"""AWS Bedrock LLM (Converse API) - same interface as OpenAICompatibleLLM.

- `json`   : forced tool call whose input schema is the requested JSON schema (reliable structured output)
- `stream` : ConverseStream, bridged from boto3's blocking iterator to async without blocking the event loop
Credentials come from the standard AWS chain (env vars, profile, instance/task role). For customer data use an India-only
model ID: the India geo inference profile (Mumbai + Hyderabad; allow both ap-south-1 and ap-south-2 in IAM). Never an
`apac.` or global profile: those can process requests outside India. (23 Nov 2026: GPT-5.6 Luna and Terra have India
profiles, `in.openai.gpt-5.6-luna` / `in.openai.gpt-5.6-terra`, Mumbai + Hyderabad only.)
- reasoning summary (`LLM_REASONING_SUMMARY`, off by default): the model's own short account of its reasoning, kept in
  `meta["reasoning"]` for the trace, never said. OpenAI models never return their raw reasoning, only this summary
  (Bedrock since Oct 2026; streamed before the answer as `response.reasoning_summary_text.delta`). Streamed
  replies on the Responses route only (the agent's calls); the structured JSON calls never ask for it. It costs output
  tokens and may delay the first word: for test runs, not for live traffic. Refused by the model: dropped, once.
- reasoning effort: per call (`AGENT_REASONING_EFFORT` for the agent; default low) in
  `additionalModelRequestFields` for OpenAI models. Cached prompt tokens (`cacheReadInputTokens`) are kept in `meta`.
Stateless on purpose: our own Postgres holds the conversation (adr/0008-customer-data-protection.md).

Streamed replies through the Responses API (22 Dec 2026, `BEDROCK_STREAM_API=responses`). Office A2, 21 Dec: the first
call of every turn had 0 cached tokens. Bedrock's GPT-5.6 page: in its automatic (implicit) mode "a request reads the
cache only if it starts with an entire earlier request", and reusing a shared part (our ~3,100-token system message)
needs an explicit breakpoint, which for GPT-5.6 Luna is "Responses API only" (the model card); Converse and InvokeModel
can't set one. So `stream` posts to `https://bedrock-runtime.<region>.amazonaws.com/openai/v1/responses` (same service,
region, `in.` profile and key or IAM role as Converse), with a breakpoint after the system message, and turns its
server-sent events into the same event shapes as ConverseStream, so the hedging, the reader and the metrics are shared.
`store` is false (nothing kept by the API). `BEDROCK_CACHE_MODE`: "implicit" (default) = the system message's
breakpoint plus Bedrock's automatic one on the latest message (a turn's second call still reuses its first); "explicit"
= only the system message is cached, never the caller's (masked) words. If Bedrock refuses the Responses request
(400/403/404, before any word), this process logs it once and uses ConverseStream from then on: a call never fails
because of this route. `json` (the forced tool call) always uses Converse.

Hedged requests (18 Dec 2026). Most of a slow reply is Bedrock's wait before the first word: 0.7-2 s usually, 4-9 s at
times, for the very same request (office laptop: Bedrock's own latencyMs within 50-600 ms of ours, no retries, writing a
steady ~350 tokens/s). So both calls are streamed, and if no word has come `hedge_after_s` after sending, the same request
is sent once more. Whichever starts writing first is kept and the other is closed. At most one extra copy per request;
the extra copy's input is billed (its prompt tokens are kept in `meta["hedge_prompt_tokens"]`, so the cost on /calls
counts it). The JSON call streams the tool input; if a model's streamed JSON does not parse, that model is read without
streaming from then on (the whole reply, hedged on time instead: `hedge_after_s` + `_WRITE_S`).
"""

import asyncio
import hashlib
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


class ResponsesRefused(Exception):
    """Bedrock refused a Responses API request outright (bad request, no permission, not found): use Converse."""


_RETRY_STATUS = (429, 500, 502, 503, 504)


def responses_body(model: str, messages: list[dict], max_tokens: int | None, effort: str | None,
                   cache_mode: str = "implicit", summary: str = "") -> dict:
    """The Responses API request: the system message first with an explicit cache breakpoint after it, then the turn."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    items: list[dict] = []
    if system:
        items.append({"type": "message", "role": "developer", "content": [
            {"type": "input_text", "text": system, "prompt_cache_breakpoint": {"mode": "explicit"}}]})
    for m in messages:
        if m["role"] == "system":
            continue
        kind = "output_text" if m["role"] == "assistant" else "input_text"
        items.append({"type": "message", "role": m["role"], "content": [{"type": kind, "text": m["content"]}]})
    body: dict = {"model": model, "input": items, "stream": True, "store": False,
                  "prompt_cache_options": {"mode": "explicit" if cache_mode == "explicit" else "implicit"}}
    if system:  # the same key for the same instructions: requests that share them can land on the same cache
        body["prompt_cache_key"] = "au-voice-" + hashlib.sha256(system.encode()).hexdigest()[:16]
    if max_tokens:
        body["max_output_tokens"] = max_tokens
    if effort:
        body["reasoning"] = {"effort": effort}
        if summary:  # LLM_REASONING_SUMMARY: the model's own short account of its reasoning (never the raw reasoning)
            body["reasoning"]["summary"] = summary
    return body


def responses_events(lines) -> "Iterator[dict]":
    """Server-sent events of a streamed Responses reply -> ConverseStream-shaped events (text deltas, then usage)."""
    for line in lines:
        if not line or not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            continue
        event = jsonlib.loads(data)
        kind = event.get("type", "")
        if kind == "response.output_text.delta" and event.get("delta"):
            yield {"contentBlockDelta": {"delta": {"text": event["delta"]}}}
        elif kind == "response.reasoning_summary_text.delta" and event.get("delta"):  # comes before the answer
            yield {"contentBlockDelta": {"delta": {"reasoningContent": {"text": event["delta"]}}}}
        elif kind == "response.created":  # Bedrock has the request; the model has written nothing yet
            yield {"messageStart": {"role": "assistant"}}
        elif kind in ("response.completed", "response.incomplete"):
            # incomplete = max_output_tokens reached: what was written stands, and it is billed like any other reply
            usage = (event.get("response") or {}).get("usage") or {}
            details = usage.get("input_tokens_details") or {}
            cached, written = int(details.get("cached_tokens") or 0), int(details.get("cache_write_tokens") or 0)
            # Responses' input_tokens includes the cache reads and writes; Converse reports them apart (see _all_input)
            yield {"metadata": {"usage": {"inputTokens": max(0, int(usage.get("input_tokens") or 0) - cached - written),
                                          "outputTokens": int(usage.get("output_tokens") or 0),
                                          "reasoningTokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens"),
                                          "cacheReadInputTokens": cached, "cacheWriteInputTokens": written},
                                "incomplete": kind == "response.incomplete"}}
        elif kind in ("response.failed", "error"):
            detail = (event.get("response") or {}).get("error") or event.get("error") or event.get("message") or kind
            raise LLMError(f"Bedrock Responses stream: {str(detail)[:200]}")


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
        answers. Luna takes `reasoning.effort` and rejects a flat `reasoning_effort`. Other models get nothing."""
        effort = (effort or self.reasoning_effort or "").strip().lower()
        if not effort or model in self._no_reasoning or "openai." not in model:
            return {}
        return {"additionalModelRequestFields": {"reasoning": {"effort": effort}}}

    def _effort_sent(self, model: str, effort: str | None) -> str | None:
        fields = self._extra(model, effort).get("additionalModelRequestFields") or {}
        return (fields.get("reasoning") or {}).get("effort")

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
                 idle_reset_s: float = 50.0, hedge_after_s: float = 0.0, stream_api: str = "converse",
                 cache_mode: str = "implicit", http=None, reasoning_summary: str = ""):
        self.region, self.timeout_s, self._api_key = region, timeout_s, api_key
        self.stream_api = "responses" if (stream_api or "").strip().lower() == "responses" else "converse"
        self.cache_mode = (cache_mode or "implicit").strip().lower()
        self._http = http  # an httpx.Client for the Responses API (made on first use; tests pass a fake transport)
        self._http_injected = http is not None
        self._credentials = None  # the AWS chain's credentials, for signing when there is no API key
        self.reasoning_effort = (reasoning_effort or "").strip().lower()
        summary = (reasoning_summary or "").strip().lower()
        self.reasoning_summary = summary if summary in ("auto", "concise", "detailed") else ""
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
                if self._http is not None and self._http_owned:  # the Responses client's pool too
                    self._http.close()
                    self._http = None
                    reset = True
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
                if request.get("_responses") is not None and self.stream_api == "responses":
                    try:
                        stream = self._responses_stream(request["_responses"], a)
                    except ResponsesRefused as e:
                        if self.stream_api == "responses":
                            self.stream_api = "converse"
                            logger.warning("bedrock Responses API refused: streaming through Converse from now on",
                                           extra={"data": {"model": model, "error": str(e)[:300]}})
                        stream = None
                    if stream is not None:
                        a.stream = stream
                        if a.stop.is_set():  # the other copy won while this one waited for Bedrock
                            a.halt()
                            return
                        for event in stream.events:
                            if a.stop.is_set():
                                break
                            put((a.n, "event", event))
                        return
                converse = {k: v for k, v in request.items() if k != "_responses"}
                response = self._call(self._client.converse_stream, model, max_tokens, effort, **converse)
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

    # ── the Responses API (streamed replies, explicit cache breakpoint) ──

    @property
    def _http_owned(self) -> bool:
        return not getattr(self, "_http_injected", False)

    def _client_http(self):
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=httpx.Timeout(self.timeout_s, connect=5.0))
        return self._http

    def _headers(self, url: str, data: bytes) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
            return headers
        from botocore.auth import SigV4Auth  # an IAM role (EKS): signed like any Bedrock call
        from botocore.awsrequest import AWSRequest

        if self._credentials is None:
            import boto3

            self._credentials = boto3.Session().get_credentials()
        request = AWSRequest(method="POST", url=url, data=data, headers=headers)
        SigV4Auth(self._credentials.get_frozen_credentials(), "bedrock", self.region).add_auth(request)
        return dict(request.headers)

    def _responses_stream(self, body: dict, a: "_Attempt") -> "_ResponsesStream":
        """Open one streamed Responses request. Retries 429/5xx twice before any word; ResponsesRefused on 400/403/404."""
        url = f"https://bedrock-runtime.{self.region}.amazonaws.com/openai/v1/responses"
        data = jsonlib.dumps(body).encode()
        for attempt in range(3):
            cm = self._client_http().stream("POST", url, content=data, headers=self._headers(url, data))
            response = cm.__enter__()
            if response.status_code < 400:
                a.adapter_retries = attempt
                return _ResponsesStream(cm, response)
            text = response.read().decode(errors="replace")[:300]
            cm.__exit__(None, None, None)
            if response.status_code in _RETRY_STATUS and attempt < 2 and not a.stop.is_set():
                time.sleep(0.3 * (attempt + 1))
                continue
            if response.status_code in (400, 422) and "summary" in text.lower() and (body.get("reasoning") or {}).pop(
                    "summary", None):  # the summary refused, not the route: once more without it, and never again
                self.reasoning_summary = ""
                logger.warning("bedrock refused the reasoning summary: sending none", extra={"data": {"error": text}})
                data = jsonlib.dumps(body).encode()
                continue
            if response.status_code in (400, 403, 404, 422):
                raise ResponsesRefused(f"{response.status_code}: {text}")
            raise LLMError(f"Bedrock Responses API {response.status_code}: {text}")
        raise LLMError("Bedrock Responses API: no answer after retries")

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
                            meta.setdefault("accepted_ms", round((time.perf_counter() - start) * 1000))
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
        request: dict = dict(system=system, messages=convo)
        if self.stream_api == "responses" and "openai." in model:  # the explicit cache breakpoint (see the top)
            request["_responses"] = responses_body(model, messages, max_tokens, self._effort_sent(model, effort),
                                                   self.cache_mode, self.reasoning_summary)
        events = self._race(model, max_tokens, effort, meta, request)
        try:
            async for event in events:
                if "contentBlockDelta" in event:
                    delta = event["contentBlockDelta"]["delta"]
                    thought = (delta.get("reasoningContent") or {}).get("text")
                    if thought:  # the reasoning summary (LLM_REASONING_SUMMARY), kept for the trace, never said
                        meta["reasoning"] = meta.get("reasoning", "") + thought
                    text = delta.get("text")
                    if text:
                        if meta["ttft_ms"] is None:
                            meta["ttft_ms"] = round((time.perf_counter() - start) * 1000)
                        yield text
                elif "metadata" in event:
                    usage = event["metadata"].get("usage", {})
                    meta["prompt_tokens"] = _all_input(usage)
                    meta["completion_tokens"] = usage.get("outputTokens", 0)
                    if usage.get("reasoningTokens") is not None:  # thinking: billed as output, never seen
                        meta["reasoning_tokens"] = int(usage["reasoningTokens"])
                    if event["metadata"].get("incomplete"):
                        meta["stopped"] = "length"
                    meta["cache_read_tokens"] = usage.get("cacheReadInputTokens", 0)
                    meta["cache_write_tokens"] = usage.get("cacheWriteInputTokens", 0)
                    if meta.get("hedged"):
                        meta["hedge_prompt_tokens"] = meta["prompt_tokens"]
        except LLMError:
            raise
        except Exception as e:  # noqa: BLE001
            raise LLMError(f"Bedrock stream failed: {e}") from e
        finally:
            await events.aclose()  # consumer stopped early (e.g. caller interrupted): every copy is closed
            meta["latency_ms"] = round((time.perf_counter() - start) * 1000)
            meta["api"] = self.stream_api if "_responses" in request else "converse"

    async def close(self) -> None:
        pass


class _ResponsesStream:
    """An open Responses reply: its events (ConverseStream-shaped) and a close() that ends the connection."""

    def __init__(self, cm, response):
        self._cm, self._response = cm, response
        self.events = responses_events(response.iter_lines())

    def close(self) -> None:
        try:
            self._cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001 - already closed
            pass


def _all_input(usage: dict) -> int:
    """Every input token, cached or not, as OpenAI's prompt_tokens counts them. Bedrock's inputTokens leaves out the
    cache reads and writes (reported on their own), so the cost step's "prompt minus cached" went negative."""
    return usage.get("inputTokens", 0) + usage.get("cacheReadInputTokens", 0) + usage.get("cacheWriteInputTokens", 0)
