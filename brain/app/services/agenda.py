"""The call's one list of open requests: what the caller also asked, and what has happened to each.

The model only finds them: when a caller asks several things in one breath it answers one and lists the others
(`@also`, agent/protocol.py), and says which ones a later reply covered (`@covers`). Everything else is decided here, in
code, the same way every time:

| Situation | What happens |
|---|---|
| something was also asked | after the answer: "You'd also asked about X. Shall I go on to that?" |
| yes / "go on" | X is asked for the caller, in their own words |
| no / "that's all" | the rest are skipped |
| a new question in the middle | answered, then "Shall I go back to X?" |
| offered twice and not taken up | dropped |
| goodbye with items left | "Before you go, you'd also asked about X. Shall I cover that?" (once) |
| a hand-over to a person | the open items go to the person (the desk brief lists them) |

Items live in `CallState.agenda` (Postgres `sessions.state`), at most `MAX_KEPT` per call. This module is pure: no
database, no network, no LLM.
"""

from app.services.content import Table

MAX_NEW = 8  # separate things taken from one turn
MAX_KEPT = 20  # items kept per call (settled ones are pruned first)
MAX_OFFERS = 2  # "Shall I go on / go back to X?" at most twice; then X is let go
OPEN = "pending"

TEMPLATES = Table("agenda")  # brain/content/catalog.json, "agenda.*"
UNRECOGNISED = "followup_unrecognised_debit"  # "money got deducted" said beside another request
# What stands for the caller's words when code runs an item itself, and its name in a sentence. Hindi in the oblique
# form, to fit "... के बारे में".
_QUOTE = "There is a payment on my account that I don't recognise."
_FALLBACK = {UNRECOGNISED: ("a payment you don't recognise", "उस पेमेंट", "us payment"),
             "": ("your other question", "आपके दूसरे सवाल", "aapke dusre sawaal")}
_LANG = {"en": 0, "hi": 1, "hinglish": 2}


def say(kind: str, lang: str, **values) -> str:
    texts = TEMPLATES[kind]
    return texts.get(lang, texts["en"]).format(**values)


def find(state, item_id: int) -> dict | None:
    return next((i for i in state.agenda if i["id"] == item_id), None)


def open_items(state) -> list[dict]:
    """Newest turn first, then older ones, in the order they were asked."""
    return sorted((i for i in state.agenda if i["status"] == OPEN), key=lambda i: (-i["batch"], i["id"]))


def batch(state) -> int:
    return int(state.agenda_meta.get("batch") or 0)


def add(state, asks: list[dict], unrecognised_debit: bool = False) -> None:
    """Keep what this turn also asked: `asks` = [{"label", "quote"}] in the caller's masked words."""
    state.agenda_meta["batch"] = turn = batch(state) + 1
    new = [{"label": a.get("label", ""), "quote": a["quote"], "kind": ""} for a in asks[:MAX_NEW]]
    if unrecognised_debit and not any(i.get("kind") == UNRECOGNISED for i in state.agenda):
        new.append({"label": "", "quote": _QUOTE, "kind": UNRECOGNISED})
    next_id = max((i["id"] for i in state.agenda), default=0) + 1
    state.agenda.extend({"id": next_id + n, "batch": turn, "status": OPEN, "offered": 0, **i} for n, i in enumerate(new))
    if len(state.agenda) > MAX_KEPT:
        settled = [i for i in state.agenda if i["status"] != OPEN]
        for item in settled[: len(state.agenda) - MAX_KEPT]:
            state.agenda.remove(item)
        del state.agenda[: max(0, len(state.agenda) - MAX_KEPT)]


def hand_over(state) -> None:
    """A person is taking the call: whatever is still open goes to them (the desk brief lists it)."""
    for item in open_items(state):
        item["status"] = "handed_over"


def stop(state) -> None:
    """'No' / 'that's all' to 'Shall I go on?': the rest are skipped."""
    for item in open_items(state):
        item["status"] = "skipped"


def next_offer(state) -> dict | None:
    """The item to offer next. One already offered `MAX_OFFERS` times without being taken up is let go."""
    for item in open_items(state):
        if not item.get("label") and not item.get("kind"):
            continue  # it can't be named: "your other question" puzzles the caller (office D4 and D11, 23 Dec). It stays
            # on the list the model reads and the desk brief shows
        if int(item.get("offered") or 0) < MAX_OFFERS:
            return item
        item["status"] = "dropped"
    return None


def offer_text(state, item: dict, lang: str, bye: bool = False) -> str:
    if bye:
        return say("bye", lang, a=label(item, lang))
    if item.get("kind") == UNRECOGNISED:
        return say(UNRECOGNISED, lang)
    return say("back" if item["batch"] < batch(state) else "next", lang, a=label(item, lang))


def offer_pending(item: dict, text: str) -> dict:
    """What the "Shall I go on?" question remembers (`traces.pending`, kind agenda_next)."""
    item["offered"] = int(item.get("offered") or 0) + 1
    return {"item": item["id"], "text": text}


def unresolved(state) -> list[str]:
    """Labels of what the caller asked and nobody answered or let go (for the review and the desk brief)."""
    return [label(i, "en") for i in open_items(state)]


def label(item: dict, lang: str) -> str:
    return item.get("label") or _FALLBACK.get(item.get("kind") or "", _FALLBACK[""])[_LANG.get(lang, 0)]
