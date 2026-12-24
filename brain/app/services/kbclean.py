"""Cleaning a file's text and working out what it is, for any source (ADR 0004). No list of pages or phrases: what is
repeated is found by counting. Every function here is plain and repeatable, and says what it took out and why.

The rule everything follows: a line leaves a passage only when the same line is still in the knowledge base (elsewhere in
this file, or in the one file that keeps a website's repeated blocks) or when it is unreadable. A line with a figure, and
a table row, is never taken out as a repeat. The uploaded file itself is always kept, so any of this can be undone."""

import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from functools import lru_cache
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from app.config import ROOT
from app.domain import Block

RUN = 3  # repeated lines are page furniture only when at least this many follow each other ("Eligibility" alone is a label)
MENU_WORDS = 12  # a longer repeated line is a sentence (an offer's condition, a legal clause): it stays on every page
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b\u2060\ufeff\ufffd\ue000-\uf8ff]+|\(cid:\d+\)")
_FIGURE = re.compile(r"[₹%|$€]|\b(rs|inr)\b|\d{3,}|\d[.,]\d", re.I)
_NUMBER_ONLY = re.compile(r"^\(?(\d{1,2}|[a-z]|[ivx]+)[.):]{1,2}$", re.I)
_MOBILE = re.compile(r"(?<!\d)(?:\+?91[- ]?)?[6-9]\d{4}[- ]?\d{5}(?!\d)")
_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_DAY = r"(\d{1,2})\s*(?:st|nd|rd|th)?[\s,'’.-]*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*[\s,'’.-]*(20\d\d|\d\d)\b"
_FROM = re.compile(r"(?:w\.?\s?e\.?\s?f\.?|with effect from|effective(?: from| date)?|applicable from)\s*:?\s*" + _DAY, re.I)
_UNTIL = re.compile(r"(?:valid|offer|campaign|ends?|runs?|period)[^.\n]{0,60}?(?:till|until|upto|up to|ends? on|to|[-–])\s*" + _DAY, re.I)
_HEADER = re.compile(r"^(url|source|link|title|type|category|crawled|date|published|updated|author|language)\s*:\s*(.*)$", re.I)


def decode(data: bytes) -> tuple[str, float]:
    """The text of a file, and the share of characters that were lost (a PDF font the scraper could not read leaves NUL
    characters). Office tools save as UTF-8, UTF-16 or the Windows code page."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
    lost = (text.count("\0") + text.count("\ufffd")) / max(1, len(text))
    return text.replace("\r\n", "\n").replace("\r", "\n"), lost


def split_header(text: str) -> tuple[dict, str]:
    """("URL: ...", "Title: ...") lines at the top of a scraped file, and the text without them."""
    meta, lines = {}, text.split("\n")
    start = 1 if lines and lines[0].strip() == "---" else 0  # Markdown front matter
    n = start
    while n < len(lines) and (m := _HEADER.match(lines[n].strip())):
        meta.setdefault(m[1].lower(), m[2].strip().strip('"'))
        n += 1
    if start and n < len(lines) and lines[n].strip() == "---":
        n += 1
    elif n < len(lines) and lines[n].strip():
        return {}, text  # running text that happens to start with "Type: ..."
    if not (meta.get("url") or meta.get("source") or meta.get("link") or meta.get("title")):
        return {}, text
    meta["url"] = meta.get("url") or meta.get("source") or meta.get("link") or ""
    return meta, "\n".join(lines[n:])


def line_key(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def has_figure(text: str) -> bool:
    return bool(_FIGURE.search(text))


def may_be_menu(text: str) -> bool:
    return len(text.split()) <= MENU_WORDS and not has_figure(text) and len(re.sub(r"\W|\d", "", text)) > 2


# ───────── lines a whole website repeats ─────────

class Furniture:
    """Counts lines over the files of one website or folder. A line on many of them is furniture (menus, "you may also
    like", contact boxes). It stays in one file, its home: the page nearest the front page."""

    def __init__(self):
        self.files = 0
        self._count: Counter = Counter()
        self._home: dict[str, tuple] = {}

    def add(self, source: str, blocks: list[Block]) -> None:
        self.files += 1
        rank = (source.count("/"), len(source), source)
        for key in {line_key(b.text) for b in blocks if b.kind in ("para", "list") and may_be_menu(b.text)}:
            if key:
                self._count[key] += 1
                if key not in self._home or rank < self._home[key]:
                    self._home[key] = rank

    def lines(self) -> dict[str, tuple[str, int]]:
        """line -> (home, files). Small sets have no furniture: ten files that share a line may well mean it."""
        least = max(12, round(0.01 * self.files))
        return {k: (self._home[k][2], n) for k, n in self._count.items() if n >= least}


# ───────── cleaning one file ─────────

@dataclass
class Cleaned:
    blocks: list[Block]
    removed: list[tuple[str, str]] = field(default_factory=list)  # (the line, why)
    words_before: int = 0
    unreadable: float = 0.0  # share of the words that are letters torn apart

    def report(self) -> dict:
        after = sum(len(b.text.split()) + sum(len((c or "").split()) for r in b.rows for c in r) for b in self.blocks)
        return {"words": after, "words_removed": max(0, self.words_before - after),
                "removed": dict(Counter(why for _, why in self.removed)), "unreadable": round(self.unreadable, 2)}


def tidy(text: str) -> str:
    text = _CONTROL.sub(" ", unicodedata.normalize("NFC", text))
    text = re.sub(r"\s+", " ", text).strip()
    return table_row(text) if " | " in text else text


def table_row(line: str) -> str:
    """A row as it should be read: a column's name said once ("Charges: Processing fee | Charges: 2%" -> "Charges:
    Processing fee | 2%"), without the row's own number."""
    cells = [c.strip() for c in line.split(" | ")]
    if len(cells) > 2 and re.fullmatch(r"((s\.?|sr\.?|sl\.?)? ?no\.?: ?)?\d{1,2}[.)]?", cells[0], re.I):
        cells.pop(0)
    out, last = [], None
    for c in cells:
        head, sep, value = c.partition(": ")
        out.append(value if sep and head == last else c)
        last = head if sep else last
    return " | ".join(out)


def torn(text: str) -> bool:
    """Letters torn apart by a PDF ("( C e r ) o . r"). Latin letters only: other scripts write short words."""
    words = text.split()
    return len(words) >= 8 and sum(len(w.strip("().,")) == 1 and w.strip("().,").isascii() and w.strip("().,").isalpha()
                                   and w.lower() not in "ai" for w in words) > 0.4 * len(words)


def clean(blocks: list[Block], furniture: dict[str, tuple[str, int]] | None = None, source: str = "") -> Cleaned:
    out = Cleaned([], words_before=sum(len(b.text.split()) + sum(len((c or "").split()) for r in b.rows for c in r) for b in blocks))
    lines: list[Block] = []
    bad = total = 0
    for b in blocks:
        if b.kind == "table":
            lines.append(replace(b, rows=[[None if c is None else re.sub(r"\s+", " ", _CONTROL.sub(" ", c)).strip() for c in r] for r in b.rows]))
            continue
        text = tidy(b.text)
        total += len(text.split())
        if torn(text):
            bad += len(text.split())
            out.removed.append((text, "unreadable"))
        elif text:
            lines.append(replace(b, text=text))
    out.unreadable = bad / max(1, total)

    drop: dict[int, str] = {}
    movable = [i for i, b in enumerate(lines) if b.kind in ("para", "list")]
    keys = {i: line_key(lines[i].text) for i in movable}
    away = {k for k, (home, _) in (furniture or {}).items() if home != source}
    for run in _runs(movable, lambda i: keys[i] in away and may_be_menu(lines[i].text), lines):
        if len(run) >= RUN:
            drop.update(dict.fromkeys(run, "on many pages"))
    seen: set[str] = set()
    again: set[int] = set()
    for i in movable:  # phone and desktop copies of the same block
        if i not in drop:
            (again.add(i) if keys[i] in seen and not has_figure(lines[i].text) else seen.add(keys[i]))
    for run in _runs(movable, lambda i: i in again, lines):
        for i in run:
            if len(run) >= RUN or len(lines[i].text.split()) >= 6:
                drop[i] = "said twice"
    heading, number = "", ""
    for i, b in enumerate(lines):
        if i in drop:
            out.removed.append((b.text, drop[i]))
            continue
        if b.kind == "heading":
            heading = line_key(re.split(r"\s›\s", b.text)[-1])
        elif b.kind != "table":
            if heading and line_key(b.text) == heading and not number and i + 1 < len(lines) and lines[i + 1].kind != "heading":
                heading = ""
                continue  # the first line repeats its own heading, which every passage of the section carries
            heading = ""
            if _NUMBER_ONLY.match(b.text):  # "1." on a line of its own belongs to the next line
                number = b.text + " "
                continue
            if number:
                b, number = replace(b, text=number + b.text), ""
        out.blocks.append(b)
    return out


def _runs(order: list[int], match, lines: list[Block]) -> list[list[int]]:
    """Neighbouring lines that match. A heading in between does not end a run; a table does."""
    runs, run, last = [], [], None
    for i in order:
        broken = last is not None and any(lines[j].kind == "table" for j in range(last + 1, i))
        if match(i) and not broken:
            run.append(i)
        else:
            if run:
                runs.append(run)
            run = [i] if match(i) else []
        last = i
    return [*runs, run] if run else runs


def why_hold(blocks: list[Block], cleaned: Cleaned, lost: float) -> str:
    """A reason to ask a person before using this file, or "". Only two: it can't be read, or it is a list of people."""
    if cleaned.unreadable > 0.5 or lost > 0.08:
        return "The text can't be read: its letters were lost when the file was made. Upload the original file instead."
    text = "\n".join([b.text for b in blocks] + [" ".join(c or "" for c in r) for b in blocks for r in b.rows])
    phones = set(re.sub(r"\D", "", m)[-10:] for m in _MOBILE.findall(text))
    if len(phones) >= 25 and len(phones) * 100 > len(text.split()):
        return f"It looks like a list of people ({len(phones)} different mobile numbers). Include it only if callers may hear these."
    return ""


# ───────── what a file is ─────────

@lru_cache(maxsize=1)
def config() -> dict:
    data = json.loads((ROOT / "content" / "knowledge.json").read_text(encoding="utf-8"))
    for k in data["kinds"]:
        k["pattern"] = re.compile(k["words"], re.I) if k["words"] else None
    data["by_id"] = {k["id"]: k for k in data["kinds"]}
    return data


def kind_of(source: str, title: str, declared: str = "") -> str:
    """The kind of document: what the file says it is, else words in its address or folder, else in its title."""
    kinds = config()["kinds"]
    declared = declared.strip().lower()
    for k in kinds:
        if declared and declared in k["declared"]:
            return k["id"]
    path = re.sub(r"[/_.%\s]+", " ", unquote(urlsplit(source).path if "://" in source else source))
    for text in (path, title):
        for k in kinds:
            if text and k["pattern"] and k["pattern"].search(text):
                return k["id"]
    return "product_guide"


def weight_of(kind: str, tags: dict | None = None, today: date | None = None) -> float:
    k = config()["by_id"].get(kind)
    weight = k["weight"] if k else 1.0
    ended = (tags or {}).get("offer_until")
    return min(weight, config()["ended_offer_weight"]) if ended and str(ended) < (today or date.today()).isoformat() else weight


def _dates(pattern: re.Pattern, text: str) -> list[date]:
    found = []
    for d, m, y in pattern.findall(text):
        try:
            found.append(date(int(y) if len(y) == 4 else 2000 + int(y), _MONTHS[m[:3].lower()], int(d)))
        except ValueError:
            continue
    return found


def valid_from(kind: str, text: str, today: date) -> date | None:
    """The date rates or charges apply from, as the text states it (the newest that is not far ahead). Other kinds of
    document state dates for single clauses, which say nothing about the whole."""
    if kind not in ("rate_card", "schedule_of_charges"):
        return None
    return max((d for d in _dates(_FROM, text) if d <= today + timedelta(days=90)), default=None)


def offer_until(kind: str, text: str) -> date | None:
    return max(_dates(_UNTIL, text), default=None) if kind == "offer" else None


_VAGUE = re.compile(r"^(english|hindi|document\d*|untitled|index|home|page \d+|terms( and|&)? conditions|offer tnc|tnc|microsoft word.*|.*\.(cdr|indd|docx?|pdf|xlsx?))$", re.I)
_SKIP_SLUG = re.compile(r"^(english|hindi|index|home|default|page|en|pdfs?|www.*|)$", re.I)


def name_from_path(source: str) -> str:
    """"…/schedule-of-charges/English.pdf" -> "Schedule of charges"."""
    parts = [unquote(p) for p in PurePosixPath(urlsplit(source).path if "://" in source else source).parts if p not in ("/", ".")]
    names = [re.sub(r"(?<=\w)pdf$", "", re.sub(r"\.\w{2,5}$", "", p)) for p in parts]
    slug = next((n for n in reversed(names) if not _SKIP_SLUG.match(n.strip())), names[-1] if names else "")
    words = re.sub(r"[-_\s+]+", " ", slug).strip()
    return (words[:1].upper() + words[1:])[:90]


def best_title(meta_title: str, source: str, uses: int = 1) -> str:
    """The file's own title, unless it says nothing: a file-type word, or a title many files share. Then the name comes
    from the address, with the shared title kept after it."""
    title = re.split(r"\s[|]\s", tidy(meta_title))[0].strip()[:140]
    named = name_from_path(source)
    if not re.search(r"[^\W\d_]", title):  # no letter in it: a number, or nothing
        return named or title or "Untitled"
    if not named or line_key(named) == line_key(title) or (uses <= 1 and not _VAGUE.match(title)):
        return title
    if line_key(named) in line_key(title):
        return title
    return named if _VAGUE.match(title) or line_key(title) in line_key(named) else f"{named} ({title})"


def site_of(source: str) -> str:
    """Files are compared with files of the same website, or the same top folder."""
    if "://" in source:
        return urlsplit(source).netloc.lower()
    return source.split("/", 1)[0].lower() if "/" in source else ""
