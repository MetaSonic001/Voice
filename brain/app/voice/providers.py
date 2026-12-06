"""Speech providers behind the STT / TTS / VAD ports.

Local testing : GroqSTT (Whisper API, fast, uses the same Groq key) + EdgeTTS (free, unofficial - dev only)
Sarvam        : SarvamSTT + SarvamTTS (REST per utterance / HTTP streaming)
Sarvam, live  : SarvamRealtimeSTT + SarvamWebSocketTTS (WebSockets, one per call; the same APIs as the Pipecat engine)
Every adapter keeps one warm HTTP connection pool for low latency. Another vendor = one more class with the same
`transcribe` / `stream` method, picked in container.build_voice.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator

import httpx
import numpy as np

from app.domain import Transcript
from app.voice.audio import StreamingDecoder, to_wav

# Words Whisper should spell correctly (it uses this as context, not as an instruction). See app/voice/vocab.py.
from app.voice.vocab import hint_for  # noqa: E402
_WHISPER_LANG = {"english": "en", "hindi": "hi", "en": "en", "hi": "hi"}
_RETRY_STATUS = (429, 500, 502, 503)
logger = logging.getLogger(__name__)
# Keep idle connections for 5 minutes (httpx's default is 5 s, so most turns of a call paid a fresh TLS handshake:
# 100-250 ms). Same as the LLM client (adapters/llm.py).
KEEP_ALIVE = httpx.Limits(max_keepalive_connections=10, keepalive_expiry=300)


async def _open_connection(client: httpx.AsyncClient, path: str) -> None:
    """Open (or refresh) the pooled TLS connection with a tiny free request, so the caller's first turn doesn't pay
    for the handshake. Any reply will do; failures are ignored (the real request will report them)."""
    try:
        await client.get(path, timeout=3.0)
    except Exception:
        pass


class SpeechError(RuntimeError):
    """A speech provider failed. `out_of_credit` marks failures that retrying will not fix (no credits left,
    wrong or disabled key); `retryable` marks the brief ones (rate limit, provider busy)."""

    # Sarvam error codes that mean "top up or fix the key", even when sent with HTTP 429 (docs: errors-troubleshooting)
    NO_CREDIT_CODES = {"insufficient_quota_error", "seat_budget_exhausted_error", "invalid_api_key_error"}

    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status, self.code = status, code

    @property
    def out_of_credit(self) -> bool:
        return self.status in (401, 402, 403) or self.code in self.NO_CREDIT_CODES

    @property
    def retryable(self) -> bool:
        return self.status in _RETRY_STATUS and not self.out_of_credit


class STTError(SpeechError):
    pass


class TTSError(SpeechError):
    pass


class GroqSTT:
    name = "groq-whisper"

    def __init__(self, api_key: str, base_url: str = "https://api.groq.com/openai/v1",
                 model: str = "whisper-large-v3-turbo", timeout_s: float = 15.0, vocabulary: str = "base"):
        if not api_key:
            raise STTError("GROQ_API_KEY is required for STT_PROVIDER=groq")
        self.model, self.hint = model, hint_for(vocabulary)
        self._client = httpx.AsyncClient(base_url=base_url, headers={"Authorization": f"Bearer {api_key}"},
                                         timeout=httpx.Timeout(timeout_s, connect=5.0), limits=KEEP_ALIVE)

    async def warm(self) -> None:
        await _open_connection(self._client, "/models")

    async def transcribe(self, pcm16: bytes, rate: int) -> Transcript:
        start = time.perf_counter()
        for attempt in range(3):
            r = await self._client.post("/audio/transcriptions",
                                        files={"file": ("audio.wav", to_wav(pcm16, rate), "audio/wav")},
                                        data={"model": self.model, "response_format": "verbose_json",
                                              "temperature": "0", **({"prompt": self.hint} if self.hint else {})})
            if r.status_code in (429, 500, 502, 503) and attempt < 2:
                await asyncio.sleep(0.3 * (attempt + 1))
                continue
            if r.status_code >= 400:
                raise STTError(f"Groq STT HTTP {r.status_code}: {r.text[:200]}")
            break
        body = r.json()
        segments = body.get("segments") or []
        no_speech = max((s.get("no_speech_prob", 0.0) for s in segments), default=0.0) if segments else 0.0
        if segments:  # weight by duration: one silent segment shouldn't flag a long real utterance
            total = sum(max(s["end"] - s["start"], 0.01) for s in segments)
            no_speech = sum(s.get("no_speech_prob", 0.0) * max(s["end"] - s["start"], 0.01) for s in segments) / total
        confidence = (sum(s.get("avg_logprob", 0.0) * max(s["end"] - s["start"], 0.01) for s in segments)
                      / sum(max(s["end"] - s["start"], 0.01) for s in segments)) if segments else None
        return Transcript(text=(body.get("text") or "").strip(),
                          language=_WHISPER_LANG.get((body.get("language") or "").lower(), "other"),
                          no_speech=float(no_speech), latency_ms=round((time.perf_counter() - start) * 1000),
                          confidence=confidence, compression=max((s.get("compression_ratio", 0.0) for s in segments), default=0.0))

    async def close(self):
        await self._client.aclose()


# -- Sarvam (https://docs.sarvam.ai) --
# One API key, sent as the `api-subscription-key` header. Errors come back as {"error": {"message", "code"}}.
# 402 = no credits, 403 = bad key: never retried. 429/5xx: retried briefly. Prices (Nov 2026, pay as you go): STT
# Rs 0.49 a minute (v3 and v4 alike); TTS per 1,000 characters Rs 2 for bulbul:v4-flash, Rs 3 for bulbul:v3.
SARVAM_URL = "https://api.sarvam.ai"


def _sarvam_error(kind: type[SpeechError], what: str, status: int, body: bytes | str) -> SpeechError:
    """Turn a Sarvam error response into a SpeechError. Only the provider's own error text is kept (Sarvam's
    error bodies do not echo the audio or the text that was sent)."""
    code, message = None, body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    try:
        err = json.loads(message).get("error") or {}
        code, message = err.get("code"), err.get("message") or message
    except (ValueError, AttributeError):
        pass
    return kind(f"{what} HTTP {status}{f' {code}' if code else ''}: {message[:200]}", status, code)


class SarvamSTT:
    """Sarvam Saaras, REST: one request per finished utterance (the live WebSocket stream is a production item,
    pending-work B2.6). `codemix` mode keeps Hinglish as Hinglish (English words in Latin script)."""

    name = "sarvam-stt"
    max_seconds = 29.5  # the REST endpoint takes up to 30 s of audio per request

    def __init__(self, api_key: str, model: str = "saaras:v4", mode: str = "codemix", timeout_s: float = 15.0,
                 keyterms: list[str] | None = None):
        if not api_key:
            raise STTError("SARVAM_API_KEY is required for STT_PROVIDER=sarvam")
        self.model, self.mode = model, mode
        # words to spell right (product names, banking terms); saaras:v4 only, at most 50 of up to 64 characters
        self.keyterms = [t[:64] for t in (keyterms or [])][:50] if model.startswith("saaras:v4") else []
        self._client = httpx.AsyncClient(base_url=SARVAM_URL, headers={"api-subscription-key": api_key},
                                         timeout=httpx.Timeout(timeout_s, connect=5.0), limits=KEEP_ALIVE)

    async def warm(self) -> None:
        await _open_connection(self._client, "/")

    async def transcribe(self, pcm16: bytes, rate: int) -> Transcript:
        start = time.perf_counter()
        wav = to_wav(pcm16[: int(self.max_seconds * rate) * 2], rate)
        data = {"model": self.model, "language_code": "unknown", **({"mode": self.mode} if self.mode else {}),
                **({"keyterms": json.dumps(self.keyterms, ensure_ascii=False)} if self.keyterms else {})}
        for attempt in range(3):
            r = await self._client.post("/speech-to-text", files={"file": ("audio.wav", wav, "audio/wav")}, data=data)
            if r.status_code < 400:
                break
            err = _sarvam_error(STTError, "Sarvam STT", r.status_code, r.text)
            if not err.retryable or attempt == 2:
                raise err
            await asyncio.sleep(0.3 * (attempt + 1))
        body = r.json()
        code = (body.get("language_code") or "")[:2].lower() or None
        return Transcript(text=(body.get("transcript") or "").strip(),
                          language={"en": "en", "hi": "hi"}.get(code, "other" if code else None),
                          no_speech=0.0, latency_ms=round((time.perf_counter() - start) * 1000))

    async def close(self):
        await self._client.aclose()


class EdgeTTS:
    """Microsoft Edge read-aloud voices: free and good for development, but unofficial - not for production."""

    name = "edge-tts"

    def __init__(self, voices: dict[str, str], rate: int, speed_pct: int = 0):
        self.voices, self.rate = voices, rate
        self.speed = f"{speed_pct:+d}%"

    async def stream(self, text: str, language: str) -> AsyncIterator[bytes]:
        import edge_tts

        decoder = StreamingDecoder("mp3", self.rate)
        communicate = edge_tts.Communicate(text, self.voices.get(language, self.voices["en"]), rate=self.speed)
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                pcm = decoder.feed(chunk["data"])
                if pcm:
                    yield pcm
        tail = decoder.flush()
        if tail:
            yield tail


# Our default bulbul:v4-flash voices: the same woman (Ishita) in each reply language, customer-care / banking style.
V4_SPEAKERS = {"en": "ishita_en_customer", "hi": "ishita_hi_banking", "hinglish": "ishita_enhi_customer"}


class SarvamTTS:
    """Sarvam Bulbul over HTTP streaming (POST /text-to-speech/stream): audio arrives while it is being made.
    We ask for raw 16-bit PCM; the reply is accepted as raw PCM, WAV or MP3 (the docs don't fix which).

    `speakers` maps our reply language (en / hi / hinglish) to a voice. bulbul:v4-flash voices are personas tied to a
    language and style (ishita_en_customer); bulbul:v3 / v2 voices are bare names (priya). Mixing them up makes every
    request fail with HTTP 400, so it is refused at startup."""

    name = "sarvam-tts"
    _LANG = {"en": "en-IN", "hi": "hi-IN", "hinglish": "hi-IN"}  # the script drives pronunciation; Hinglish is Latin script

    def __init__(self, api_key: str, rate: int, model: str = "bulbul:v4-flash", speakers: dict[str, str] | None = None,
                 timeout_s: float = 15.0, pace: float = 1.0):
        if not api_key:
            raise TTSError("SARVAM_API_KEY is required for TTS_PROVIDER=sarvam")
        self.rate, self.model = rate, model
        persona = model.startswith("bulbul:v4")
        self.speakers = speakers or (dict(V4_SPEAKERS) if persona else {"en": "priya"})
        for language, speaker in self.speakers.items():
            if persona != ("_" in speaker):
                need = "a persona ID such as ishita_en_customer (SARVAM_V4_SPEAKERS)" if persona else \
                    "a bare voice name such as priya (SARVAM_SPEAKER)"
                raise TTSError(f"{model} needs {need}; got '{speaker}' for {language}")
        self.pace = min(max(pace, 0.5), 2.0)  # v3 and v4-flash accept 0.5-2.0
        self._client = httpx.AsyncClient(base_url=SARVAM_URL,
                                         headers={"api-subscription-key": api_key, "Content-Type": "application/json"},
                                         timeout=httpx.Timeout(timeout_s, connect=5.0), limits=KEEP_ALIVE)

    @property
    def voice_tag(self) -> str:
        """Everything that changes how a phrase sounds; the phrase cache on disk is keyed by it."""
        voices = ",".join(f"{k}:{v}" for k, v in sorted(self.speakers.items()))
        return f"{self.name}|{self.model}|{voices}|{self.pace}|{self.rate}"

    def speaker(self, language: str) -> str:
        return self.speakers.get(language) or self.speakers.get("en") or next(iter(self.speakers.values()))

    async def warm(self) -> None:
        await _open_connection(self._client, "/")

    def body(self, text: str, language: str) -> dict:
        body = {"text": text, "language_code": self._LANG.get(language, "en-IN"), "speaker": self.speaker(language),
                "model": self.model, "pace": self.pace, "speech_sample_rate": self.rate, "output_audio_codec": "linear16"}
        if self.model.startswith("bulbul:v2"):  # v3 and later always normalise numbers/dates and reject this flag
            body["enable_preprocessing"] = True
        return body

    async def stream(self, text: str, language: str) -> AsyncIterator[bytes]:
        body = self.body(text, language)
        for attempt in range(3):  # retried only before any audio was passed on
            async with self._client.stream("POST", "/text-to-speech/stream", json=body) as r:
                if r.status_code < 400:
                    async for pcm in pcm_stream(r.aiter_bytes(), r.headers.get("content-type", ""), self.rate):
                        yield pcm
                    return
                err = _sarvam_error(TTSError, "Sarvam TTS", r.status_code, await r.aread())
            if not err.retryable or attempt == 2:
                raise err
            await asyncio.sleep(0.3 * (attempt + 1))

    async def close(self):
        await self._client.aclose()


async def pcm_stream(chunks: AsyncIterator[bytes], content_type: str, rate: int) -> AsyncIterator[bytes]:
    """A streamed TTS reply -> PCM16 mono pieces. Handles raw PCM, a WAV header in front (its size fields may be 0
    while streaming, so only the 'data' marker is looked for) and MP3. Samples are kept whole across pieces."""
    head, decoder, carry = b"", None, b""
    async for chunk in chunks:
        if head is not None:  # still deciding what the stream is
            head += chunk
            if len(head) < 12:
                continue
            if "mpeg" in content_type or "mp3" in content_type or head[:3] == b"ID3":
                decoder = StreamingDecoder("mp3", rate)
                chunk = head
            elif head[:4] == b"RIFF":
                at = head.find(b"data", 12)
                if at < 0 or len(head) < at + 8:
                    continue  # the header isn't complete yet
                chunk = head[at + 8:]
            else:
                chunk = head
            head = None
        if decoder:
            pcm = decoder.feed(chunk)
        else:
            chunk = carry + chunk
            usable = len(chunk) - (len(chunk) % 2)
            pcm, carry = chunk[:usable], chunk[usable:]
        if pcm:
            yield pcm
    if head:  # a very short reply (< 12 bytes): treat it as raw PCM
        usable = len(head) - (len(head) % 2)
        if usable:
            yield head[:usable]
    if decoder:
        tail = decoder.flush()
        if tail:
            yield tail


# -- Sarvam over WebSockets (the latest streaming APIs; the same ones the Pipecat engine uses) --
# STT: Saaras realtime, wss://api.sarvam.ai/speech-to-text-realtime/ws (saaras:v4). Our own VAD decides the turn
# ("manual" endpointing): we send speech_start / speech_end, Sarvam sends transcript.final after each speech_end.
# TTS: Bulbul over wss://api.sarvam.ai/text-to-speech/ws: config once, then text + flush per sentence, audio back as it
# is made, then a "final" event. Protocols as in Sarvam's docs and Pipecat 1.17's SarvamRealtimeSTTService /
# SarvamTTSService, so both voice engines talk to Sarvam the same way.
SARVAM_STT_WS = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
SARVAM_TTS_WS = "wss://api.sarvam.ai/text-to-speech/ws"
_STT_CHUNK_MS = 50  # audio goes out in 50 ms pieces (Pipecat's cadence)


def _ws_connect(url: str, headers: dict, timeout_s: float):
    from websockets.asyncio.client import connect

    return connect(url, additional_headers=headers, open_timeout=timeout_s, max_size=None, ping_interval=20)


class SarvamRealtimeSTT:
    """Sarvam Saaras realtime over a WebSocket. A live call opens one stream (`open_stream`) and sends audio the whole
    time; `transcribe` (voice notes, and the fallback when a stream breaks) sends one utterance on its own socket."""

    name = "sarvam-realtime-stt"

    def __init__(self, api_key: str, model: str = "saaras:v4", mode: str = "codemix", keyterms: list[str] | None = None,
                 stream_type: str = "fast", url: str = SARVAM_STT_WS, final_timeout_s: float = 3.0,
                 timeout_s: float = 10.0):
        if not api_key:
            raise STTError("SARVAM_API_KEY is required for STT_PROVIDER=sarvam_realtime")
        self._key, self.model, self.mode, self.stream_type, self.url = api_key, model, mode, stream_type, url
        self.keyterms = [t[:64] for t in (keyterms or [])][:50] if model.startswith("saaras:v4") else []
        self.final_timeout_s, self.timeout_s = final_timeout_s, timeout_s

    def url_for(self, rate: int) -> str:
        from urllib.parse import urlencode

        params = {"language_code": "auto", "stream_type": self.stream_type, "endpointing": "manual",
                  "encoding": "linear16", "sample_rate": rate, "model": self.model, "mode": self.mode,
                  "return_timestamps": "false"}
        if self.keyterms:
            params["keyterms"] = json.dumps(self.keyterms, ensure_ascii=False)
        return f"{self.url}?{urlencode(params)}"

    def connect(self, rate: int):
        return _ws_connect(self.url_for(rate), {"API-SUBSCRIPTION-KEY": self._key}, self.timeout_s)

    def open_stream(self, rate: int, preroll_ms: int = 300) -> "SarvamSTTStream":
        stream = SarvamSTTStream(self, rate, preroll_ms)
        stream.start()
        return stream

    async def warm(self) -> None:  # nothing pooled: each call opens its own stream
        return None

    async def transcribe(self, pcm16: bytes, rate: int) -> Transcript:
        stream = self.open_stream(rate, preroll_ms=0)
        try:
            stream.speech_start()
            stream.audio(pcm16)
            return await stream.speech_end()
        finally:
            await stream.close()

    async def close(self):
        return None


class SarvamSTTStream:
    """One call's realtime STT socket. Called synchronously from the session's audio loop; a sender task keeps the
    order (audio, speech_start, audio, speech_end...). Outside an utterance the audio is held back `preroll_ms`, so
    the first syllables (heard before our VAD was sure it was speech) still reach Sarvam after speech_start."""

    def __init__(self, owner: SarvamRealtimeSTT, rate: int, preroll_ms: int):
        from collections import deque

        self.o, self.rate = owner, rate
        self._chunk = rate * 2 * _STT_CHUNK_MS // 1000
        self._lag: deque[bytes] = deque()
        self._lag_bytes, self._lag_max = 0, rate * 2 * preroll_ms // 1000
        self._live = False  # an utterance is open (between speech_start and speech_end)
        self._buf = bytearray()
        self._out: asyncio.Queue = asyncio.Queue()
        self._pending: deque = deque()  # (future, sent_at, text so far) per speech_end awaiting its final
        self._carry: list[str] = []  # finals that arrived while the utterance was still open
        self._task: asyncio.Task | None = None
        self._lost = False  # the socket broke while an utterance was open
        self.failures = 0
        self.closed = False

    @property
    def open(self) -> bool:
        return self._live

    @property
    def dead(self) -> bool:
        """Gave up reconnecting: the session transcribes another way for the rest of the call."""
        return self.failures >= 3

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run())

    # ── called from the session (synchronous) ──
    def audio(self, pcm: bytes) -> None:
        if self.closed:
            return
        if self._live or not self._lag_max:
            self._push(pcm)
            return
        self._lag.append(pcm)
        self._lag_bytes += len(pcm)
        while self._lag_bytes > self._lag_max:
            old = self._lag.popleft()
            self._lag_bytes -= len(old)
            self._push(old)

    def speech_start(self) -> None:
        if self._live or self.closed:
            return
        self._flush()
        self._out.put_nowait(("speech_start", None))
        self._live, self._carry, self._lost = True, [], False
        for pcm in self._lag:
            self._push(pcm)
        self._lag.clear()
        self._lag_bytes = 0

    def speech_end(self) -> asyncio.Future:
        """Close the open utterance; the future gets its transcript (or an error: the caller then falls back)."""
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        if self.dead or (not self._live and self._lost):  # the socket broke during this utterance
            self._lost, self._live = False, False
            fut.set_exception(STTError("Sarvam realtime STT: the stream broke during the utterance"))
            return fut
        if not self._live:
            fut.set_result(Transcript("", None, 0.0, 0))
            return fut
        self._flush()
        self._out.put_nowait(("speech_end", None))
        self._live = False
        self._pending.append((fut, time.perf_counter(), self._carry))
        self._carry = []
        loop.call_later(self.o.final_timeout_s, lambda: fut.done() or fut.set_exception(
            STTError("Sarvam realtime STT: no final transcript in time")))
        return fut

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self._out.put_nowait(("end", None))
        if self._task:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), 0.5)
            except (asyncio.TimeoutError, Exception):
                self._task.cancel()
        self._fail(STTError("stream closed"))

    # ── internals ──
    def _push(self, pcm: bytes) -> None:
        self._buf += pcm
        while len(self._buf) >= self._chunk:
            self._out.put_nowait(("audio", bytes(self._buf[: self._chunk])))
            del self._buf[: self._chunk]

    def _flush(self) -> None:
        if self._buf:
            self._out.put_nowait(("audio", bytes(self._buf)))
            self._buf.clear()

    def _fail(self, error: Exception) -> None:
        while self._pending:
            fut = self._pending.popleft()[0]
            if not fut.done():
                fut.set_exception(error)

    async def _run(self) -> None:
        """Connect, send and receive; after a dropped socket reconnect (up to 3 times in a row). Utterances caught in a
        drop fail, and the session transcribes their audio another way."""
        import base64

        while not self.closed and self.failures < 3:
            try:
                async with self.o.connect(self.rate) as ws:
                    first = json.loads(await asyncio.wait_for(ws.recv(), self.o.timeout_s))
                    if first.get("event") == "error":
                        raise STTError(f"Sarvam realtime STT refused the session: {str(first)[:200]}")
                    self.failures = 0

                    async def send():
                        while True:
                            kind, data = await self._out.get()
                            if kind == "audio":
                                await ws.send(json.dumps({"event": "audio_input",
                                                          "audio": base64.b64encode(data).decode("ascii")}))
                            else:
                                await ws.send(json.dumps({"event": kind}))
                                if kind == "end":
                                    return

                    sender = asyncio.create_task(send())
                    try:
                        async for raw in ws:
                            self._received(json.loads(raw))
                            if sender.done():
                                break
                    finally:
                        sender.cancel()
                if not self.closed:
                    raise STTError("Sarvam realtime STT: the socket was closed")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.failures += 1
                logger.warning("sarvam realtime stt: %s", f"{type(e).__name__}: {str(e)[:200]}")
                self._fail(e if isinstance(e, STTError) else STTError(f"Sarvam realtime STT: {type(e).__name__}"))
                self._lost = self._lost or self._live
                self._live, self._carry = False, []
                while not self._out.empty():  # audio queued for the broken socket is dropped
                    self._out.get_nowait()
                if not self.closed:
                    await asyncio.sleep(0.3 * self.failures)
            else:
                return

    def _received(self, msg: dict) -> None:
        event = msg.get("event")
        if event == "transcript.final":
            text = (msg.get("text") or "").strip()
            if not self._pending:  # a final while the utterance is still open: keep it for that utterance
                if text:
                    self._carry.append(text)
                return
            fut, sent_at, carry = self._pending.popleft()
            code = (msg.get("language_code") or msg.get("language") or "")[:2].lower() or None
            if not fut.done():
                fut.set_result(Transcript(" ".join(carry + ([text] if text else [])).strip(),
                                          {"en": "en", "hi": "hi"}.get(code, "other" if code else None), 0.0,
                                          round((time.perf_counter() - sent_at) * 1000)))
        elif event == "error":
            logger.warning("sarvam realtime stt error event: %s", str(msg)[:200])
            self._fail(STTError(f"Sarvam realtime STT error: {str(msg.get('message') or msg)[:200]}"))


class SarvamWebSocketTTS(SarvamTTS):
    """Sarvam Bulbul over a WebSocket. A live call keeps one socket (`open_session`); `stream` alone (fixed phrases,
    voice notes) uses a short-lived one. Same voices, pace and checks as SarvamTTS."""

    name = "sarvam-tts-ws"

    def __init__(self, api_key: str, rate: int, model: str = "bulbul:v4-flash", speakers: dict[str, str] | None = None,
                 timeout_s: float = 10.0, pace: float = 1.0, url: str = SARVAM_TTS_WS):
        super().__init__(api_key, rate, model, speakers, timeout_s, pace)
        self._key, self.url, self.timeout_s = api_key, url, timeout_s

    def connect(self):
        return _ws_connect(f"{self.url}?model={self.model}&send_completion_event=true",
                           {"api-subscription-key": self._key}, self.timeout_s)

    def config(self, language: str) -> dict:
        return {"target_language_code": self._LANG.get(language, "en-IN"), "speaker": self.speaker(language),
                "speech_sample_rate": str(self.rate), "enable_preprocessing": True, "min_buffer_size": 50,
                "max_chunk_length": 150, "output_audio_codec": "linear16", "output_audio_bitrate": "128k",
                "pace": self.pace, "model": self.model}

    def open_session(self) -> "SarvamTTSSession":
        return SarvamTTSSession(self)

    async def warm(self) -> None:
        return None

    async def stream(self, text: str, language: str) -> AsyncIterator[bytes]:
        session = self.open_session()
        try:
            async for pcm in session.stream(text, language):
                yield pcm
        finally:
            await session.close()


class SarvamTTSSession:
    """One call's TTS socket: one sentence at a time. A sentence cut off by an interruption leaves audio in flight,
    so the socket is replaced before the next sentence (as Pipecat does)."""

    def __init__(self, owner: SarvamWebSocketTTS):
        self.o = owner
        self._cm = self._ws = None
        self._language: str | None = None
        self._dirty = False
        self._lock = asyncio.Lock()
        self._keepalive: asyncio.Task | None = None

    async def connect(self) -> None:
        """Open the socket ahead of the first sentence (the call's start), so that sentence doesn't wait for it."""
        async with self._lock:
            await self._ensure()

    async def _ensure(self) -> None:
        if self._ws is not None and not self._dirty:
            return
        await self._drop()
        self._cm = self.o.connect()
        try:
            self._ws = await self._cm.__aenter__()
        except Exception as e:
            self._cm = self._ws = None
            raise TTSError(f"Sarvam TTS WebSocket: {type(e).__name__}: {str(e)[:150]}") from e
        self._language, self._dirty = None, False
        if self._keepalive is None:
            self._keepalive = asyncio.create_task(self._ping())

    async def _drop(self) -> None:
        if self._cm is not None:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception:
                pass
        self._cm = self._ws = None

    async def _ping(self) -> None:
        while True:
            await asyncio.sleep(15)
            if self._ws is not None and not self._lock.locked():
                try:
                    await self._ws.send(json.dumps({"type": "ping"}))
                except Exception:
                    self._dirty = True

    async def stream(self, text: str, language: str) -> AsyncIterator[bytes]:
        async with self._lock:
            await self._ensure()
            ws = self._ws
            finished = False
            try:
                if language != self._language:
                    await ws.send(json.dumps({"type": "config", "data": self.o.config(language)}))
                    self._language = language
                await ws.send(json.dumps({"type": "text", "data": {"text": text}}))
                await ws.send(json.dumps({"type": "flush"}))
                import base64

                carry = b""
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), self.o.timeout_s))
                    kind = msg.get("type")
                    if kind == "audio":
                        pcm = base64.b64decode((msg.get("data") or {}).get("audio") or "")
                        if pcm[:4] == b"RIFF":
                            at = pcm.find(b"data", 12)
                            pcm = pcm[at + 8:] if at >= 0 else b""
                        pcm = carry + pcm
                        usable = len(pcm) - len(pcm) % 2
                        pcm, carry = pcm[:usable], pcm[usable:]
                        if pcm:
                            yield pcm
                    elif kind == "event" and (msg.get("data") or {}).get("event_type") == "final":
                        finished = True
                        return
                    elif kind == "error":
                        data = msg.get("data") or {}
                        raise TTSError(f"Sarvam TTS: {str(data.get('message') or data)[:200]}",
                                       code=data.get("code"))
            except (TTSError, asyncio.CancelledError, GeneratorExit):
                raise
            except Exception as e:
                raise TTSError(f"Sarvam TTS WebSocket: {type(e).__name__}: {str(e)[:150]}") from e
            finally:
                if not finished:
                    self._dirty = True  # interrupted or failed mid-sentence: a fresh socket for the next one

    async def close(self) -> None:
        if self._keepalive:
            self._keepalive.cancel()
            self._keepalive = None
        await self._drop()


class SileroVAD:
    """Silero VAD (bundled model, no download). ~1 ms per 32 ms frame on CPU. One instance per call."""

    frame_samples = 512  # at 16 kHz

    def __init__(self, rate: int = 16000):
        if rate != 16000:
            raise ValueError("SileroVAD expects 16 kHz audio")
        import torch
        from silero_vad import load_silero_vad

        # Note: never call torch.set_num_threads() here - it is process-wide and would throttle the
        # embedder and reranker. The VAD model is tiny (~3 ms per 32 ms frame) either way.
        self._torch = torch
        self._model = load_silero_vad()
        self.rate = rate

    def prob(self, frame: bytes) -> float:
        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        with self._torch.no_grad():
            return float(self._model(self._torch.from_numpy(samples), self.rate).item())

    def reset(self) -> None:
        self._model.reset_states()
