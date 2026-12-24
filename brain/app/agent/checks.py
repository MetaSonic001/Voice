"""Every sentence the model writes is checked in code before the caller hears it.

1. Safety: no instructions, secrets or prompt text (services/guard.unsafe_output, one check for every reply).
2. Figures: a number the model wrote itself (outside a slot) must appear in what it was given: the caller's words,
   the passages, the holdings index or a capability's facts (services/numbers, one figure check for every reply).
   A rate or amount written in words can't be checked, so it fails too.
3. Hidden values: "NAME_1" is what the PII check left in place of a name. It is never said (office D6, 24 Dec).
4. Slots: every slot must exist in the table; code fills it with the trusted value.

A sentence that fails is dropped and recorded; it is never repaired by guessing.
"""

import re
from dataclasses import dataclass, field

from app.agent.hidden import TOKEN
from app.agent.slots import SLOT, Slots
from app.services.guard import unsafe_output
from app.services.numbers import allowed_numbers, clean_markup, spelled_figures, unsupported_numbers


_BRIDGE = re.compile(r"^\s*((let me|i'?ll|i will|allow me to) (check|look|find|see|confirm|get|pull|fetch)|"
                     r"(one|just a|give me a) moment|ek (minute|second|pal)|main (check|dekh)|मैं (चेक|देख)|"
                     # words between: "मैं आपके अकाउंट के प्रकार के अनुसार जानकारी देखती हूँ" (office B2, 23 Dec)
                     r"मैं [^।?]{0,80}(चेक कर|देख)(ती|ता|ूँगी|ूंगी|ूँगा|ूंगा| लेती| लेता| रही| रहा)|"
                     r"main [^.?]{0,60}(check|dekh)(ti|ta| karti| karta| kar rahi| kar raha))", re.I)


def is_bridge(sentence: str) -> bool:
    """A "let me check..." line: fine while code works, never an answer on its own."""
    return bool(_BRIDGE.match(sentence))


@dataclass
class Checker:
    slots: Slots
    sources: str  # every text the model was given that may contain a figure
    lang: str = "en"
    allowed: set[str] = field(default_factory=set)
    dropped: list[dict] = field(default_factory=list)
    used: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.allowed = allowed_numbers(self.sources)

    def sentence(self, text: str) -> str | None:
        written = SLOT.sub(" ", text)
        if unsafe_output(written, self.sources):
            return self._drop(text, "unsafe")
        if TOKEN.search(written):
            return self._drop(text, "hidden value")
        bad = unsupported_numbers(written, self.allowed) or self._in_words(written)
        if bad:
            return self._drop(text, "figure", figures=bad)
        try:
            filled, used = self.slots.fill(text, self.lang)
        except KeyError as missing:
            return self._drop(text, "slot", slot=str(missing))
        self.used += used
        cleaned = clean_markup(filled).strip()
        return cleaned or None

    def _in_words(self, text: str) -> list[str]:
        """A rate or an amount written in words ("saat point paanch percent") can't be checked, so it isn't said, unless
        the caller or a source said it that way."""
        known = self.sources.lower()
        return [f for f in spelled_figures(text) if f.lower() not in known]

    def _drop(self, text: str, why: str, **detail) -> None:
        self.dropped.append({"why": why, "words": len(text.split()), **detail})
        return None
