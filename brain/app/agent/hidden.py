"""Who the caller meant when the PII check hid the name (office D6 and D7, 24 Dec).

"Did my payment to Suresh go through?" reaches the model as "... to [NAME_1] ...", so it asks code for the payee
"NAME_1". The model never needs the name; code does. Here code matches the words that were hidden with the payees in the
verified caller's own transactions, and searches with the name as the bank's records spell it.

- The hidden words stay in this process until the call or its verification ends, and never longer than `KEEP_S` after
  the last one was kept (a timer: agent/turn.py). They are never saved, logged or sent to the LLM.
- Never a code or a number, also not one said in words ("four five six"): what our own rules mask (services/privacy.py)
  is taken out first, and a turn that names a code or hides a number word keeps nothing at all.
- After a restart, or on another copy of the brain, the name is simply not known.
- Only a payee the caller already has can be found this way. Nothing is guessed: two different ones = not known.
"""

import re
import time
import unicodedata
from difflib import SequenceMatcher

from app.domain import Customer
from app.services.privacy import has_number_word, names_a_code, redact

# What a hidden value looks like: the PII model's [NAME_1] or NAME_1, and our own rules' [name] (services/privacy.py)
TOKEN = re.compile(r"\[?\b[A-Z]{2,}(?:_[A-Z]+)*_\d+\b(?:[^\]\[]{0,20}\])?|\[[a-z][a-z ]{1,14}\]", re.I)
_WORD = re.compile(r"[a-z]{3,}|[\u0900-\u0963\u0970-\u097f]{2,}", re.I)
KEEP_S, KEEP_CALLS, KEEP_TURNS = 1800, 200, 5


def hidden_words(raw: str, masked: str) -> list[str]:
    """The words only the PII model took out of `raw`. Nothing from a turn that may hold a spoken code."""
    if names_a_code(raw):
        return []
    shown = {w.lower() for w in _WORD.findall(TOKEN.sub(" ", masked))}
    words = [w for w in (x.lower() for x in _WORD.findall(TOKEN.sub(" ", redact(raw)))) if w not in shown]
    return [] if has_number_word(" ".join(words)) else words


def _sound(word: str) -> str:
    """The consonants of a word in either script, so "सुरेश" and "Suresh" compare equal. Hindi letters are read from
    their Unicode names ("DEVANAGARI LETTER SHA")."""
    out = []
    for ch in unicodedata.normalize("NFD", word.lower()):
        name = unicodedata.name(ch, "")
        if name.startswith("DEVANAGARI LETTER "):
            letter = name.rsplit(" ", 1)[-1].lower()
            out.append("ch" if letter in ("ca", "cha") else letter)
        elif name == "DEVANAGARI SIGN ANUSVARA":
            out.append("n")
        elif ch.isascii():
            out.append(ch)
    text = "".join(out)
    for a, b in (("ph", "f"), ("ch", "1"), ("ck", "k"), ("c", "k"), ("q", "k"), ("x", "ks"), ("w", "v"), ("z", "j"), ("1", "ch")):
        text = text.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", re.sub(r"[aeiouhy]", "", text))


def _same(heard: str, word: str) -> bool:
    if heard.isascii():
        return heard == word or (min(len(heard), len(word)) >= 4 and SequenceMatcher(None, heard, word).ratio() >= 0.8)
    return len(_sound(word)) >= 2 and _sound(heard) == _sound(word)


def payees(customer: Customer) -> list[str]:
    names = [t.counterparty for a in customer.accounts for t in a.transactions]
    names += [t.merchant for c in customer.credit_cards for t in c.transactions]
    return list(dict.fromkeys(n for n in names if n))


def payee_meant(words: list[str], names: list[str]) -> str:
    """The payee those words name, in lower case, or the part several payees share ("sharma"). "" when it isn't clear."""
    found = {}
    for name in names:
        hit = tuple(w for w in (x.lower() for x in _WORD.findall(name)) if any(_same(h, w) for h in words))
        if hit:
            found[name.lower()] = hit
    most = max(map(len, found.values()), default=0)
    best = {n: hit for n, hit in found.items() if len(hit) == most}
    if len(best) == 1:
        return next(iter(best))
    shared = set(best.values())
    text = " ".join(next(iter(shared))) if len(shared) == 1 else ""
    return text if text and all(text in n for n in best) else ""


class HiddenWords:
    """The words hidden in each call's last few turns, in memory only."""

    def __init__(self) -> None:
        self._calls: dict[str, tuple[float, list[list[str]]]] = {}

    def expire(self) -> None:
        now = time.monotonic()
        self._calls = {k: v for k, v in self._calls.items() if now - v[0] < KEEP_S}

    def forget(self, session_id: str) -> None:
        """The call, or its verification, ended."""
        self._calls.pop(session_id, None)

    def add(self, session_id: str | None, raw: str, masked: str) -> bool:
        """True when something was kept."""
        self.expire()
        now, words = time.monotonic(), hidden_words(raw, masked)
        if not session_id or not words:
            return False
        turns = self._calls.pop(session_id, (now, []))[1]
        self._calls[session_id] = (now, [*turns, words][-KEEP_TURNS:])
        while len(self._calls) > KEEP_CALLS:
            self._calls.pop(next(iter(self._calls)))
        return True

    def with_payee(self, session_id: str | None, args: dict, customer: Customer | None) -> dict:
        """The arguments to run with: a hidden payee replaced by the one the caller meant (the newest turn that names
        one). A copy: the model's own arguments, which are logged, keep the hidden form."""
        keys = [k for k in ("payee", "who") if TOKEN.search(str(args.get(k) or ""))]
        turns = self._calls.get(session_id or "", (0.0, []))[1]
        if not keys or customer is None or not turns:
            return args
        names = payees(customer)
        meant = next((m for words in reversed(turns) if (m := payee_meant(words, names))), "")
        return args | dict.fromkeys(keys, meant) if meant else args
