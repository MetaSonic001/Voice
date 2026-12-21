"""Which row of a rate table covers the tenure the caller asked about: decided in code, not by the model.

Rate cards list ranges ("18 Months 1 Day to 24 Months", "24 Months 1 Day to 30 Months"). Asked "2 years", a model
picked the 24-months-1-day row (7.60%) instead of the row that ends at 24 months (7.50%) (Groq, 21 Dec, the office
rate card). Both figures are in the passage, so the figure check cannot catch it. Code finds the row and the prompt
points the model at it; the figures still come from the passage text itself.

Tenures are compared as months × 30 + days: exact for the rate card's month boundaries, approximate for a question
asked in days (rare).
"""

import re

_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "half": 0.5}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(_WORDS) + r")"
_ASKED = re.compile(_NUM + r"\s*(years?|yrs?|saal|varsh|months?|mahin[ae]|days?|din)\b", re.I)
_PART = re.compile(r"(\d+)\s*(years?|months?|days?)", re.I)
_ROW = re.compile(r"Tenure:\s*", re.I)


def _days(n: float, unit: str) -> float:
    unit = unit.lower()
    if unit.startswith(("y", "saal", "varsh")):
        return n * 360
    if unit.startswith(("mon", "mah")):
        return n * 30
    return n


def asked_tenure(question: str) -> tuple[str, float] | None:
    """("2 years", 720) from "FD rate for 2 years?"; None when no tenure or more than one is named."""
    found = _ASKED.findall(question)
    if len(found) != 1:
        return None
    num, unit = found[0]
    n = _WORDS.get(num.lower()) if num.lower() in _WORDS else float(num)
    return f"{num} {unit}", _days(float(n), unit)


def _bound(text: str) -> float | None:
    parts = _PART.findall(text)
    return sum(_days(float(n), u) for n, u in parts) if parts else None


def matching_rows(text: str, days: float) -> list[str]:
    """The table rows ("Tenure: A to B | ...") of one passage whose range contains `days`, word for word."""
    rows = []
    for segment in _ROW.split(text)[1:]:
        span, _, _ = segment.partition("|")
        low, sep, high = span.partition(" to ")
        lo, hi = _bound(low), _bound(high)
        if sep and lo is not None and hi is not None and lo <= days <= hi:
            rows.append("Tenure: " + segment.strip())
    return rows


def covering_part(question: str, kept: list, ranked: list) -> list:
    """A rate table is stored in parts of a few rows each, and the parts read almost alike, so the part holding the
    asked tenure's row can rank below the cut (office A2, 22 Dec: "FD rate for senior citizens for 2 years?" ranked
    it 5th of the rate card's parts; 3 reached the model, none with the 24-month row, and it refused). When no kept
    passage has the row, the best-ranked result that has exactly one is added. At most one, and only from results the
    search already ranked: no new search."""
    asked = asked_tenure(question)
    if not asked or any(len(matching_rows(h.text, asked[1])) == 1 for h in kept):
        return []
    return next(([h] for h in ranked if len(matching_rows(h.text, asked[1])) == 1), [])


def row_note(question: str, text: str) -> str:
    """One line for the prompt under a passage: the row that covers the asked tenure ("" when none or not a table)."""
    asked = asked_tenure(question)
    if not asked:
        return ""
    rows = matching_rows(text, asked[1])
    if len(rows) != 1:
        return ""
    return f"(Code: for {asked[0]}, the row that covers it is: {rows[0]})"
