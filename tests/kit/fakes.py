"""Deterministic stand-ins for tests: no downloads, no network, fast."""

import base64
import json
import hashlib
import math
import re


_WORD = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


class FakeEmbedder:
    """Bag-of-words hashed into a fixed-size unit vector: similar wording -> similar vectors."""

    name, dim = "fake-embedder", 64

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for tok in _tokens(text):
                vec[int(hashlib.md5(tok.encode()).hexdigest(), 16) % self.dim] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out

    def embed_query(self, text: str) -> list[float]:
        return self.embed([text])[0]


class FakeReranker:
    name = "fake-reranker"

    def score(self, query: str, passages: list[str]) -> list[float]:
        q = set(_tokens(query))
        return [len(q & set(_tokens(p))) / (len(q) or 1) for p in passages]


class FakeLLM:
    """The agent's one call by keyword rules, in its output format (app/agent/protocol.py). A product question is
    answered with the first passage line that shares two words with it. `json`: the background calls (summary, judge)."""

    async def json(self, model, system, user, schema, max_tokens=400, effort=None):
        kinds = {"string": "", "integer": 0, "number": 0, "boolean": False, "array": [], "object": {}}
        out = {k: (p.get("enum") or [kinds.get(p.get("type"), "")])[0] for k, p in schema.get("properties", {}).items()}
        return out, {"model": model, "latency_ms": 1, "prompt_tokens": 0, "completion_tokens": 0, "retries": 0}

    async def stream(self, model, messages, meta, max_tokens=400, effort=None):
        meta.update(model=model, ttft_ms=1, latency_ms=1, prompt_tokens=0, completion_tokens=0, retries=0)
        for part in re.split(r"(\s+)", self.reply(messages)):
            yield part

    def reply(self, messages: list[dict]) -> str:
        user = next(m["content"] for m in messages if m["role"] == "user")
        question = user.rsplit("Caller now:", 1)[-1].split("\n\nWrite your reply in", 1)[0].strip()
        parts = [p.strip() for p in re.split(r"\band then\b|;", question) if p.strip()] or [question]
        lang = "hi" if re.search(r"[ऀ-ॿ]", question) else "en"
        last = messages[-1]["content"]
        if "Result of " in last:
            return self._after(last, user, parts[0], lang)
        head = f"@lang {lang}\n" + "".join(f'@also {json.dumps({"label": p[:60], "ask": p}, ensure_ascii=False)}\n'
                                           for p in parts[1:4])
        if "OPEN QUESTION" in user and re.search(r"nahi.*\b(credit|debit) wala", parts[0].lower()):
            return f"@dept cards\n{head}@reply choose " + json.dumps({"card": parts[0].lower().split()[-2]}) + "\n"
        if "OPEN QUESTION" in user and (said := re.match(r"\s*(yes|no|haan|nahi)\b", parts[0].lower())):
            reply = f"@reply {'yes' if said[1] in ('yes', 'haan') else 'no'}\n"
            rest = re.split(r"[.?!]\s+", parts[0])[-1] if re.search(r"[.?!]\s+\w", parts[0]) else ""
            return self._first(rest, user, head + reply) if rest else f"@dept general\n{head}{reply}"  # "No. What is ...?"
        return self._first(parts[0], user, head)

    def _first(self, question: str, user: str, head: str) -> str:
        q = question.lower()
        verified = "caller IS verified" in user
        card = "credit" if "credit" in q else "debit" if "debit" in q else ""
        last4 = (re.search(r"\bending (\d{4})\b", q) or ["", ""])[1]
        amount = next((float(x.replace(",", "")) for x in re.findall(r"\b\d[\d,]{2,}\b", q) if x != last4), 0)

        def do(dept: str, name: str, **args) -> str:
            return f"@dept {dept}\n{head}@do {name} {json.dumps(args)}\nLet me check that."

        if re.search(r"don't recogni[sz]e|didn't make|did not make", q):
            return do("fraud", "report_fraud", what="unrecognised_debit", card=card, amount=amount)
        if re.search(r"stolen|lost my card|card is lost", q):
            return do("fraud", "report_fraud", what="lost_card", card=card, last4=last4)
        if re.search(r"connect me|\b(human|executive|agent)\b|fraud team", q):
            return do("general", "connect_person", team="fraud" if "fraud" in q else "general", asked=True)
        if re.search(r"\b(unblock|block)\b", q):
            return do("cards", "card_action", type="unblock" if "unblock" in q else "block", card=card, last4=last4,
                      block="permanent" if "permanent" in q else "temporary" if "temporar" in q else "")
        if re.search(r"\b(enable|disable|switch on|switch off)\b", q):
            return do("cards", "card_action", type="controls", card=card, last4=last4,
                      **{use: "off" if re.search(r"disable|switch off", q) else "on" for use, word in
                         (("ecom", "online"), ("international", "international"), ("pos", "shop")) if word in q})
        if re.search(r"atm did not|charged twice|debited but|money got deducted", q):
            kind = "atm_cash_not_dispensed" if "atm" in q else "double_charge" if "twice" in q else "payment_failed_debited"
            return do("general", "report_problem", type=kind, amount=amount)
        if re.search(r"\b(my|mera|meri|mere)\b", q) and re.search(r"balance|transaction|emi|outstanding|statement", q):
            if not verified:
                return do("deposits", "verify")
            if "transaction" in q:
                return do("deposits", "transactions", count=int((re.search(r"\blast (\d{1,2})\b", q) or [0, 5])[1]),
                          account="all" if "both" in q else "")
            kind, field = ("loan", "next_emi") if "emi" in q else ("cc", "outstanding") if "outstanding" in q else ("acct", "balance")
            ids = [n for n in ("1", "2") if f"{{{kind}.{n}." in user or f"{kind}.{n}" in user]
            said = " ".join(f"The one ending {{{kind}.{n}.last4}}: {{{kind}.{n}.{field}}}." for n in ids)
            return f"@dept deposits\n{head}{said}"
        found = self._line(q, user)
        return f"@dept deposits\n{head}{found}" if found else f"@dept general\n{head}@cannot\n"

    def _after(self, last: str, user: str, question: str, lang: str) -> str:
        head = f"@dept deposits\n@lang {lang}\n"
        if "Result of transactions" in last:
            return head + "Your latest one is a {txn.1.kind} of {txn.1.amount} on {txn.1.date}."
        return head + (self._line(question.lower(), last) or self._line(question.lower(), user) or "@cannot\n")

    @staticmethod
    def _line(question: str, text: str) -> str:
        shown = text.partition("Passages:\n")[2]
        shown = re.split(r"\n\n(?:Last turns:|OPEN QUESTION|Caller now:|Now answer)", shown)[0]
        q = set(_tokens(question))
        for line in (ln.strip("-# ").strip() for ln in shown.splitlines() if not re.match(r"\[\d+\]", ln)):
            if line and len(q & set(_tokens(line))) >= 2:
                return line
        return ""


# ───────── voice fakes ─────────

import asyncio  # noqa: E402

import numpy as np  # noqa: E402

from app.domain import Transcript  # noqa: E402
from app.voice.audio import rms, tone  # noqa: E402


class FakeVAD:
    """Speech = loud frame. Tests build 'speech' from tones and 'silence' from zeros."""

    frame_samples = 512

    def prob(self, frame: bytes) -> float:
        return 1.0 if rms(frame) > 1000 else 0.0

    def reset(self) -> None:
        pass


def dominant_hz(pcm: bytes, rate: int = 16000) -> int:
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if np.max(np.abs(samples), initial=0) < 1000:
        return 0
    spectrum = np.abs(np.fft.rfft(samples))
    return int(round(np.fft.rfftfreq(samples.size, 1 / rate)[int(np.argmax(spectrum))] / 100) * 100)


class FakeSTT:
    """Recognises which scripted utterance it heard from the tone frequency (100 Hz buckets)."""

    name = "fake-stt"

    def __init__(self, script: dict[int, tuple[str, float]], delay_s: float = 0.05):
        self.script, self.delay_s, self.calls = script, delay_s, []

    async def transcribe(self, pcm16: bytes, rate: int) -> Transcript:
        await asyncio.sleep(self.delay_s)
        hz = dominant_hz(pcm16, rate)
        text, no_speech = self.script.get(hz, ("", 1.0))
        self.calls.append(hz)
        return Transcript(text, "en", no_speech, int(self.delay_s * 1000))


class FakeTTS:
    """Quiet tone (never mistaken for caller speech): 100 ms per word, delivered in two chunks."""

    name = "fake-tts"

    def __init__(self, rate: int = 16000, ms_per_word: int = 100):
        self.rate, self.ms_per_word, self.spoken = rate, ms_per_word, []

    async def stream(self, text: str, language: str):
        self.spoken.append(text)
        pcm = tone(max(1, len(text.split())) * self.ms_per_word, self.rate, freq=440, amplitude=300)
        half = len(pcm) // 2 // 2 * 2
        await asyncio.sleep(0.01)
        yield pcm[:half]
        await asyncio.sleep(0.01)
        yield pcm[half:]


class _FakeSarvamSocket:
    """In-memory stand-in for Sarvam's realtime STT socket: collects the audio between speech_start and speech_end
    and answers with transcript.final for the tone it heard. Like the real stream, each stretch is transcribed on its
    own: when a scripted text continues the previous final, only the new words come back."""

    def __init__(self, owner: "FakeStreamingSTT"):
        self.o, self.buf, self.inbox, self.prev = owner, bytearray(), asyncio.Queue(), ""

    async def __aenter__(self):
        if self.o.refuse:
            raise ConnectionError("refused")
        self.o.sockets += 1
        self.inbox.put_nowait(json.dumps({"event": "session.begin"}))
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        event = msg["event"]
        self.o.events.append(event)
        if event == "audio_input":
            self.buf += base64.b64decode(msg["audio"])
        elif event == "speech_start":
            self.buf.clear()
        elif event == "speech_end":
            pcm = bytes(self.buf)
            self.buf.clear()
            asyncio.get_running_loop().call_later(self.o.delay_s, self._final, pcm)
        elif event == "end":
            self.inbox.put_nowait(None)

    def _final(self, pcm: bytes) -> None:
        if self.o.silent:
            return  # never answers: the session must time out and fall back
        hz = dominant_hz(pcm, self.o.rate)
        self.o.heard.append(hz)
        text, _ = self.o.script.get(hz, ("", 1.0))
        said = text[len(self.prev):].strip() if self.prev and text.startswith(self.prev) else text
        self.prev = text or self.prev
        self.inbox.put_nowait(json.dumps({"event": "transcript.final", "text": said, "language_code": "en-IN"}))

    async def recv(self) -> str:
        return await self.inbox.get()

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        msg = await self.inbox.get()
        if msg is None:
            raise StopAsyncIteration
        return msg


class FakeStreamingSTT(FakeSTT):
    """FakeSTT plus a realtime stream: the real SarvamSTTStream (preroll lag, ordering, reconnects, timeouts) runs over
    an in-memory socket, so session tests cover the streaming path without a network. `transcribe` is the
    one-request fallback (FakeSTT)."""

    name = "fake-streaming-stt"

    def __init__(self, script, delay_s: float = 0.05, rate: int = 16000):
        super().__init__(script, delay_s)
        self.rate, self.timeout_s, self.final_timeout_s = rate, 2.0, 0.5
        self.events: list[str] = []
        self.heard: list[int] = []
        self.sockets, self.refuse, self.silent = 0, False, False
        self.streams: list = []

    def connect(self, rate: int):
        return _FakeSarvamSocket(self)

    def open_stream(self, rate: int, preroll_ms: int = 300):
        from app.voice.providers import SarvamSTTStream

        stream = SarvamSTTStream(self, rate, preroll_ms)
        stream.start()
        self.streams.append(stream)
        return stream


class FakeSocketTTS(FakeTTS):
    """FakeTTS plus a per-call session, like SarvamWebSocketTTS. `broken` makes the session fail before any audio."""

    name = "fake-socket-tts"

    def __init__(self, rate: int = 16000, ms_per_word: int = 100):
        super().__init__(rate, ms_per_word)
        self.broken, self.session_sentences, self.failures = False, [], []

    def open_session(self):
        return _FakeTTSSession(self)

    def failed(self, error: Exception) -> None:
        self.failures.append(error)


class _FakeTTSSession:
    def __init__(self, owner: FakeSocketTTS):
        self.o, self.connected, self.closed = owner, False, False

    async def connect(self) -> None:
        self.connected = True

    async def stream(self, text: str, language: str):
        if self.o.broken:
            raise RuntimeError("socket broke")
        self.o.session_sentences.append(text)
        async for pcm in FakeTTS.stream(self.o, text, language):
            yield pcm

    async def close(self) -> None:
        self.closed = True
