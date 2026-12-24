"""The one call's output format, read while it streams.

The model writes a few header lines, each starting with "@", then the words to say:

    @dept deposits
    @lang en
    @do transactions {"account": "acct.1", "count": 5}
    Let me pull up your last five transactions.

- `@dept`: one of the departments (app/departments/).
- `@lang`: en | hi | hinglish (how the reply is written).
- `@reply`: only when one of code's own questions is open ("which card?"): what the caller's words mean for it
  (yes | no | choose {...} | other), or `unfinished` on any turn when they stopped mid-sentence. A reading, never a
  permission: code decides what follows (ADR 0007).
- `@also`: another thing the caller asked in the same breath, kept on the call's one list of open requests.
- `@covers`: numbers of open requests this reply answers.
- `@cannot`: the model has no answer (no passage or result answers it); code says the bank's own line.
- `@do`: at most one capability request, with JSON arguments. The words after it are the bridge line, said while it
  runs. Without `@do`, the words are the answer.
- Customer facts are never written as values: the model writes a slot (`{acct.1.balance}`) and code fills it.

A plain text format, not the provider's tool calling: the same on every provider, cheap in tokens, and it streams
(the header is known after a few tokens, so the bridge line can be spoken while the rest is still arriving).
"""

import json
import re
from dataclasses import dataclass, field

_LANGS = {"en", "hi", "hinglish"}
REPLIES = ("yes", "no", "choose", "other", "unfinished")
MAX_ALSO = 3
MAX_LINES = 12  # every kind of header line once, and MAX_ALSO: more than this is a model repeating itself


@dataclass
class Header:
    department: str = ""
    language: str = ""
    capability: str = ""
    args: dict = field(default_factory=dict)
    bad_args: bool = False  # @do with arguments that are not a JSON object
    cannot: bool = False  # @cannot: nothing it was given answers the question
    reply: str = ""  # one of REPLIES: how the caller answered the question that is open
    reply_args: dict = field(default_factory=dict)
    also: list[dict] = field(default_factory=list)  # other requests in the same sentence: {"label", "ask", "problem"}
    covers: list[int] = field(default_factory=list)
    empty: bool = False  # the model wrote nothing at all


class OutputReader:
    """Feed it the stream's text pieces; it returns ("header", Header) once, then ("text", piece) items."""

    def __init__(self) -> None:
        self._buf = ""
        self._h = Header()  # filled line by line
        self.header: Header | None = None  # set once the header is complete
        self.lines = 0
        self.runaway = False  # past MAX_LINES: the header closed as it stood and the rest of the stream is not read

    def feed(self, delta: str) -> list[tuple[str, object]]:
        if self.header is not None:
            return [("text", delta)] if delta and not self.runaway else []
        self._buf += delta
        out: list[tuple[str, object]] = []
        while self.header is None:
            stripped = self._buf.lstrip()
            if not stripped:
                return out
            if not stripped.startswith("@"):
                return self._finish_header(stripped)
            if "\n" not in stripped:
                return out  # a header line still arriving
            if self.lines >= MAX_LINES:  # office D15, 24 Dec: the same @also line again and again, for 375 s
                self.runaway = True
                return self._finish_header("")
            self.lines += 1
            line, rest = stripped.split("\n", 1)
            after = self._read_line(line.strip())
            self._buf = f"{after}\n{rest}" if after else rest
        return out

    def flush(self) -> list[tuple[str, object]]:
        """The stream ended. A last header line without a newline is read; nothing else is lost."""
        if self.header is None:
            stripped = self._buf.strip()
            if stripped.startswith("@"):
                stripped = self._read_line(stripped)
            return self._finish_header(stripped)
        return []

    # ── internals ──

    def _finish_header(self, text: str) -> list[tuple[str, object]]:
        self.header = self._h
        self.header.empty = not text and self._h == Header()
        self._buf = ""
        out: list[tuple[str, object]] = [("header", self.header)]
        if text:
            out.append(("text", text))
        return out

    def _read_line(self, line: str) -> str:
        """Reads one header line into the header; returns any words written after it on the same line (20 Dec:
        `@do transactions {...} Let me check.`), which are the start of what to say."""
        h = self._h
        key, _, value = line[1:].partition(" ")
        value = value.strip()
        if key == "dept":
            h.department = value.partition(" ")[0].lower()
        elif key == "cannot":
            h.cannot = True
        elif key == "reply":
            name, _, raw = value.partition(" ")
            name = re.sub(r"[^a-z]", "", name.lower())
            h.reply = name if name in REPLIES else ""
            args, rest = _json(raw.strip())
            h.reply_args = args
            return rest
        elif key == "also":
            args, rest = _json(value)
            if args and len(h.also) < MAX_ALSO:
                h.also.append({k: str(args.get(k) or "")[:200] for k in ("label", "ask", "problem")})
            return rest
        elif key == "covers":
            h.covers = [int(n) for n in re.findall(r"\d+", value)][:MAX_ALSO]
        elif key == "lang":
            lang = value.lower()
            h.language = lang if lang in _LANGS else ""
        elif key == "do":
            name, _, raw = value.partition(" ")
            h.capability = re.sub(r"[^a-z_]", "", name.lower())
            raw = raw.strip()
            if raw.startswith("{"):
                try:
                    args, end = json.JSONDecoder().raw_decode(raw)
                except json.JSONDecodeError:
                    h.bad_args = True
                    return ""
                h.args = args if isinstance(args, dict) else {}
                return raw[end:].strip()
            return raw  # no arguments: anything else on the line is words
        return ""


def _json(raw: str) -> tuple[dict, str]:
    """(the JSON object a header line starts with, the words after it). Unreadable JSON is dropped: ({}, "")."""
    if not raw.startswith("{"):
        return {}, ""
    try:
        args, end = json.JSONDecoder().raw_decode(raw)
    except json.JSONDecodeError:
        return {}, ""
    return (args if isinstance(args, dict) else {}), raw[end:].strip()
