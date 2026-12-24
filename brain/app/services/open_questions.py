"""The question the agent has left open ("Shall I block your card?", "Which of these payments?", "Shall I raise a
complaint?"), whatever it is about, and what a reply to it says (ADR 0006, 0007).

One mechanism for every kind of question. A new kind is one row in `KINDS` and one line in `describe`:
- `describe`: the question as the agent's model reads it, with its choices and none of the caller's values;
- `certain`: the reply is one code can be sure of, so no LLM call is needed ("yes", "no", "the second one", "6712");
- every other reply goes to the agent's one LLM call, which says what the caller meant (`@reply`), and
  `Journeys.as_read` decides what follows;
- `asks_again`: left for another topic, the question is asked again after that topic is answered;
- `urgent`: a lost card or an unknown payment: kept until it is dealt with or clearly refused.

The bank steps themselves (what a yes does) are in services/journeys.py. No I/O here.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.domain import Customer
from app.services import actions as card_actions
from app.services.confirm import block_preference, consents_to, declines, plain_no, read_reply
from app.services.desk import DEPARTMENTS
from app.services.says import new_request
from app.services.workflows import Candidate


@dataclass(frozen=True)
class Kind:
    department: str  # the agent's department whose request this is
    asks_again: bool  # the caller's own request: asked again after another topic. An offer of ours is not


KINDS = {
    "action": Kind("cards", True),  # shall I block / unblock / change it?
    "action_target": Kind("cards", True),  # which card?
    "block_type": Kind("cards", True),  # temporarily or permanently?
    "fraud_pick": Kind("fraud", True),  # which of these payments?
    "fraud_followup": Kind("fraud", True),  # shall I raise it and connect you to the fraud team?
    "ticket": Kind("general", True),  # shall I raise a complaint / dispute / request?
    "handoff": Kind("general", False),  # shall I connect you to a colleague?
    "lead": Kind("sales", False),  # shall our team call you?
}
# Offers that change nothing on an account or a card: here the model's reading of a "yes" is enough. A card change
# always needs the caller's own clear yes, read in code (`consents_to`, ADR 0007).
OFFERS = ("handoff", "lead", "ticket", "fraud_followup")
CARD_TOPICS = ("credit_card", "debit_card", "charges")  # words that belong to a card question


def readable(p: dict | None) -> bool:
    """The agent's model may read a reply to this question."""
    return str((p or {}).get("kind") or "") in KINDS


def lost_card(p: dict | None) -> bool:
    """A step that protects a lost or stolen card, before it is blocked."""
    return bool(((p or {}).get("then") or {}).get("lost"))


def urgent(p: dict | None) -> bool:
    """Something may still be taken from the caller: a lost card not blocked yet, or a payment they don't recognise."""
    p = p or {}
    if p.get("kind") == "fraud_followup":
        return not p.get("lost")  # after a lost card is blocked, only an offer is left
    return p.get("kind") == "fraud_pick" or (p.get("then") or {}).get("kind") == "fraud_followup"


def department(p: dict | None) -> str:
    """The agent's department this question belongs to ("" = not one the model may read)."""
    return "" if not readable(p) else "fraud" if urgent(p) else KINDS[p["kind"]].department


def asks_again(p: dict | None) -> bool:
    return readable(p) and KINDS[p["kind"]].asks_again


def subject(p: dict | None) -> str:
    """What the question is about, to tell one request from another. Blocking a card is one subject, whether it was asked
    for or came from a lost card: a new question about it replaces the old one."""
    p = p or {}
    if p.get("kind") not in ("action", "action_target", "block_type"):
        return "fraud" if urgent(p) else str(p.get("kind") or "")
    action = (p.get("plan") or {}).get("action") or (p.get("req") or {}).get("type") or ""
    return "block" if action in ("block", "temp_block") else str(action)


def team(p: dict) -> str:
    """The bank's team a person for this question comes from."""
    plan = p.get("plan") or p.get("req") or {}
    if p.get("kind") in ("action", "action_target", "block_type"):
        return "credit_cards" if "credit" in (plan.get("kind"), plan.get("card")) else "debit_cards"
    return p.get("department") or ("fraud" if urgent(p) else "general")


def describe(p: dict | None, customer: Customer | None = None) -> str:
    """The open question as the model reads it: what was asked and the choices, never a card's digits, an amount or a
    payee. "" when it is not a question the model may read."""
    p = p or {}
    kind = p.get("kind")
    if kind == "action":
        plan = p["plan"]
        what = {"temp_block": "temporarily block", "block": "permanently block", "unblock": "unblock"}.get(
            plan["action"], "change the settings of")
        return f"shall I {what} your {card_name(plan['kind'], plan.get('variant', ''))}?"
    if kind == "block_type":
        return 'should I block the card temporarily or permanently? Choices: {"block": "temporary"} or {"block": "permanent"}'
    if kind == "action_target":
        names = {(k, c.last4): card_name(k, getattr(c, "variant", "") or "")
                 for k, c in (card_actions._cards(customer) if customer else [])}
        listed = "; ".join(f"option {i}: {names.get((c['card'], c['last4']), c['card'] + ' card')}"
                           for i, c in enumerate(p.get("cards") or [], 1))
        doing = {"block": "block", "unblock": "unblock"}.get((p.get("req") or {}).get("type"), "change")
        return f"which card should I {doing}? {listed}"
    if kind == "fraud_pick":
        listed = "; ".join(f"option {i}: a {'card' if c.get('card_kind') else c.get('channel') or 'bank'} payment"
                           for i, c in enumerate(p.get("cands") or [], 1))
        return (f"which of these payments do you not recognise? {listed}; option 0: none of them. A choice may also be "
                '{"who": "<payee they named, in English letters>"} or {"amount": <number>}')
    if kind == "fraud_followup":
        return f"shall I {'raise it as a dispute and ' if p.get('ticket') else ''}connect you to our fraud team?"
    if kind == "ticket":
        what = {"dispute": "dispute", "service_request": "request"}.get(p.get("ticket_kind", ""), "complaint")
        return f"shall I raise a {what} with our {_team(p)} team?"
    if kind == "handoff":
        return f"shall I connect you to our {_team(p)} team?"
    if kind == "lead":
        return "would you like someone from our team to call you?"
    return ""


def _team(p: dict) -> str:
    return DEPARTMENTS.get(p.get("department") or "general", DEPARTMENTS["general"])[0]


def certain(p: dict, raw: str, customer: Callable[[], Customer | None]) -> bool:
    """True when code can be sure what this reply means, so the turn needs no LLM call. `customer` is only read when
    the reply may name one of their cards."""
    kind = p.get("kind")
    if not raw.strip() or plain_no(raw):
        return True
    if kind == "action" and consents_to(raw, p["plan"]):
        return True
    if kind in OFFERS:
        return read_reply(raw, strict=True) == "yes" and not _CARD_ORDER.search(raw) and not new_request(raw)
    if len(raw.split()) > 6 or read_reply(raw) in ("no", "question") or declines(raw) or new_request(raw, keep=CARD_TOPICS):
        return False
    if kind == "action":
        return p["plan"]["action"] in ("temp_block", "block") and bool(block_preference(raw))
    if kind == "block_type":
        return bool(PERMANENT.search(raw)) != bool(TEMPORARY.search(raw))
    if kind == "action_target":
        return bool(re.search(r"(?<!\d)\d{4}(?!\d)", raw) or card_kind(raw)
                    or ordinal(raw, len(p.get("cards") or [])) is not None or named_card(raw, customer()))
    if kind == "fraud_pick":
        return pick_payment(raw, [Candidate(**c) for c in p.get("cands") or []]) is not None
    return False


_CARD_ORDER = re.compile(r"\b(un)?block\b|\b(en|dis)able\b|\bswitch\b|ब्लॉक", re.I)  # "please block it" accepts no offer


def model_view(step) -> str:
    """What a bank step said, as the next turns' model may read it: no digits, and nothing that came from the caller's
    records (payments, payees, a manager's name)."""
    p = step.pending or {}
    from_records = (step.fields or p.get("kind") in ("fraud_pick", "fraud_followup", "ticket") or p.get("department") == "priority"
                    or (p.get("then") or {}).get("what"))
    if from_records:
        asked = describe(p)
        return "(You told them details from the bank's records.)" + (f" You asked: {asked}" if asked else "")
    return no_digits(" ".join(step.sentences))


def no_digits(text: str) -> str:
    return re.sub(r"₹?\s?\d[\d,.]*\d|\d", "••", text)


# ───────── choices, read from the caller's words ─────────

PERMANENT = re.compile(r"\bperman\w*|\bfor good\b|\breplace\w*|\bnew card\b|naya card|hamesha|परमानेंट|स्थायी|हमेशा|नया कार्ड", re.I)
TEMPORARY = re.compile(r"\btempor\w*|\btemp\b|for now|for a while|abhi ke liye|kuch (time|der|din)|टेम्पररी|अस्थायी|अभी के लिए|कुछ (समय|दिन)", re.I)
_CREDIT = re.compile(r"credit|क्रेडिट|zenith|ananta|laksya", re.I)
_DEBIT = re.compile(r"debit|डेबिट|atm card|rupay|visa", re.I)
_KIND_WORD = re.compile(r"credit|क्रेडिट|debit|डेबिट", re.I)
_NOT_AFTER = {"nahi", "nahin", "mat", "नहीं", "मत"}  # Hindi: "debit nahi" - the card word comes first
_NOT_BEFORE = {"not", "don't", "dont"}  # English: "not the debit card"
_LEADING_NO = re.compile(r"^(?:\s*(?:no|nahi|nahin|nope|नहीं|na)\b[\s,.!]*)+", re.I)
_CLAUSE = re.compile(r"[,.;।!?]|\b(?:but|lekin|balki|instead|par)\b|लेकिन|बल्कि", re.I)
_NAME_WORD = re.compile(r"[a-zऀ-ॿ]+|\d+", re.I)


def card_kind(raw: str) -> str:
    """'credit' | 'debit' | '' from a reply to "which card?". A kind said with "not" / "nahi" next to it is the one the
    caller does NOT mean: "debit nahi, credit wala" -> credit; "not the debit card" -> credit (call d5bce0dd took the
    "debit" in "nahi, debit nahi" as the answer). A leading "no" / "nahi" answers the question, it negates nothing."""
    text = _LEADING_NO.sub("", raw)
    wanted, refused = set(), set()
    for clause in _CLAUSE.split(text):
        if not clause:
            continue
        toks = [t.lower() for t in re.findall(r"[\w'ऀ-ॿ]+", clause)]
        kinds = [(i, "credit" if re.match(r"credit|क्रेडिट", t, re.I) else "debit") for i, t in enumerate(toks) if _KIND_WORD.match(t)]
        hit = set()
        for n, t in enumerate(toks):  # "nahi" refuses the card word just before it, "not" the one just after it
            if t in _NOT_AFTER:
                near = [k for k in kinds if 0 < n - k[0] <= 3]
                hit.update(near[-1:])
            elif t in _NOT_BEFORE:
                near = [k for k in kinds if 0 < k[0] - n <= 3]
                hit.update(near[:1])
        for k in kinds:
            (refused if k in hit else wanted).add(k[1])
    if len(wanted) == 1:
        return wanted.pop()
    if not wanted and len(refused) == 1:  # "not the debit one": the other kind
        return "credit" if refused.pop() == "debit" else "debit"
    if not wanted and not refused:  # a product name: "Zenith", "RuPay"
        return "credit" if _CREDIT.search(raw) else "debit" if _DEBIT.search(raw) else ""
    return ""


def card_name(kind: str, variant: str) -> str:
    return " ".join(x for x in (variant, kind, "card") if x)


def _name_words(text: str) -> list[str]:
    return _NAME_WORD.findall(text.lower().replace("+", " plus "))


def named_card(raw: str, customer: Customer | None) -> tuple[str, str] | None:
    """(kind, last4) of the one card whose product name the caller said ("the Zenith Plus one", "jenith plus"), with a
    little room for how speech-to-text spells it. None if no card, or more than one, matches."""
    if customer is None:
        return None
    heard = _name_words(raw)

    def said(word: str) -> bool:
        return any(w == word or (len(word) >= 4 and SequenceMatcher(None, w, word).ratio() >= 0.8) for w in heard)

    found = {(k, c.last4) for k, c in card_actions._cards(customer)
             if (name := [w for w in _name_words(getattr(c, "variant", "") or "") if w not in ("card", "debit", "credit")])
             and all(said(w) for w in name)}
    return found.pop() if len(found) == 1 else None


# Feminine forms too: "card" and "payment" are feminine in Hindi ("पहली card", call b7f369eb, 18 Dec).
# A bare "pehle" / "पहले" is also "before" / "first, tell me...": it counts only as "pehle wala".
_ORDINALS = ((0, r"\b(first|1st|pehla|pehli|pahla|pahli|pehle wal[aei])\b|पहला|पहली|पहले वाल[ाीे]"),
             (1, r"\b(second|2nd|dusra|dusri|doosra|doosri|dusre)\b|दूसरा|दूसरी|दूसरे"),
             (2, r"\b(third|3rd|teesra|teesri|tisra|tisri)\b|तीसरा|तीसरी|तीसरे"),
             # "last" only with "one" / "wala" after it: "maybe last week" is not a pick
             (-1, r"\blast (one|wala|wali|card|payment)\b|\b(aakhri|akhri|aakhiri)\b|आखिरी|आख़िरी"))


def ordinal(raw: str, n: int) -> int | None:
    """The position in a list of `n` items that "the second one" / "पहली वाली" / "the last one" names, or None."""
    low = (raw or "").lower()
    found = {i for i, pattern in _ORDINALS if re.search(pattern, low)}
    if len(found) != 1:  # none, or "not the first, the second": left to the other readings
        return None
    i = found.pop()
    return (i if i >= 0 else n + i) if -n <= i < n else None


def pick_payment(raw: str, cands: list[Candidate]) -> Candidate | None:
    """Which of the listed payments the caller means: "the second one", or the amount said. None if it can't tell."""
    low = raw.lower()
    if (i := ordinal(low, len(cands))) is not None:
        return cands[i]
    amounts = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", low) if n.replace(",", "").replace(".", "").isdigit()}
    hits = [c for c in cands if any(abs(c.amount - a) <= max(a * 0.02, 1) for a in amounts)]
    return hits[0] if len(hits) == 1 else None
