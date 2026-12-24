"""Wording and lookups for the verified caller's own data, in English, Hindi and Hinglish: amounts, dates, how a
transaction is said, which account was meant, double charges, recent charges.

Used by the bank's journeys (services/journeys.py), the journey capabilities and the agent's slots. The figures come
straight from the bank data. Only the last 4 digits of any account, card, deposit or loan are ever said.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.services.content import Table
from app.domain import Account, Customer, Transaction


PERIODS = ("", "today", "yesterday", "last_7_days", "this_week", "this_month", "last_month", "last_30_days")


_HI_MONTHS = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"]


@dataclass
class PersonalQuery:
    topic: str = "other"
    detail: str = ""  # one of DETAILS
    account: str = ""  # which savings account: "salary", "4521", "digital", "second", "all", or "" (not said)
    item: str = ""  # which FD / loan / card: last 4 digits ("7824", "6712") or a type ("home", "personal", "zenith")
    card: str = ""  # debit | credit | "" (for card questions)
    direction: str = "any"  # any | debit | credit
    period: str = ""
    count: int = 0  # number of transactions asked for (0 = default 5)
    min_amount: float = 0
    amount: float = 0  # an amount the caller mentions ("the ₹799 debit", "around 2,000")
    keyword: str = ""  # a word to match in transactions: channel, merchant or person ("upi", "rajesh", "restaurant")
    total: bool = False  # "how much did I spend": sum the matching transactions


@dataclass
class PersonalAnswer:
    sentences: list[str]
    outcome: str = "answered"  # answered | clarify
    fields: list[str] = field(default_factory=list)  # what was disclosed (audit)
    needs_kb: str = ""  # the answer needs the knowledge base too (e.g. "benefits of the Value savings account")
    offer: dict = field(default_factory=dict)  # the answer ends with an offer a "yes" should carry out:
    # {"handoff": dept} | {"ticket": category} | {"action": request}
    kb_optional: bool = False  # the knowledge-base part only adds to the bank facts: if the KB has no answer, say only those
    after: list[str] = field(default_factory=list)  # said after the knowledge-base part (e.g. the offer to review a charge)


# ───────── wording ─────────
# Short, warm and natural: what a good phone banker would say. {placeholders} are filled in code.

# Why money is on hold, said in the caller's language: the bank gives the reason in English ("a pending card payment at a
# fuel station"). A Hindi sentence with an English aside in brackets was read out as one run-on phrase (PM review, 17 Nov).
# Production: the core bank sends a hold reason code, mapped here the same way.
_HOLD_REASONS = {"a pending card payment at a fuel station": ("फ्यूल स्टेशन पर कार्ड से किया गया एक पेमेंट अभी पेंडिंग है",
                                                             "fuel station par card se kiya gaya ek payment abhi pending hai")}


def hold_reason(reason: str | None, lang: str) -> str:
    """The hold reason as a clause in the caller's language; English (or an unknown reason) as the bank gave it."""
    if lang == "en" or not reason:
        return reason or "a pending payment"
    known = _HOLD_REASONS.get(reason.strip().lower())
    if known:
        return known[0 if lang == "hi" else 1]
    return "एक पेमेंट अभी पेंडिंग है" if lang == "hi" else "ek payment abhi pending hai"


T = Table("bank")  # brain/content/catalog.json, "bank.*"


CHARGE_NAMES = {"amb_shortfall": ("not keeping the minimum balance", "न्यूनतम बैलेंस न रखने", "minimum balance na rakhne"),
                "sms_alerts": ("SMS alerts", "SMS अलर्ट", "SMS alerts"),
                "debit_card_annual_fee": ("the debit card annual fee", "डेबिट कार्ड सालाना फीस", "debit card annual fee"),
                "emi_bounce": ("an EMI bounce", "EMI बाउंस", "EMI bounce")}
_L = {"en": 0, "hi": 1, "hinglish": 2}


def fill(table: dict, key: str, lang: str, **values) -> str:
    """One fixed sentence from a template table (personal.T, journeys.J, actions.W, conversation.TEMPLATES), in the
    caller's language (English when a language is missing), with the values filled in."""
    if "acct" in values and "Acct" not in values:  # "{Acct}" starts a sentence with the account
        values["Acct"] = _cap(values["acct"])
    text = table[key].get(lang, table[key]["en"])
    text = text.format(**values) if values else text
    return re.sub(r"आपके (\d{4}) वाला", r"आपके \1 वाले", text)  # "आपके 6712 वाले कार्ड पर" (oblique case)


def t(key: str, lang: str, **values) -> str:
    return fill(T, key, lang, **values)


def money(amount: float) -> str:
    """Indian digit grouping: 946213 -> '9,46,213'."""
    whole, paise = divmod(round(amount * 100), 100)
    s = str(whole)
    head, tail = s[:-3], s[-3:]
    while len(head) > 2:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    out = (head + "," + tail) if head else tail
    return f"{out}.{paise:02d}" if paise else out


def day(d: date | None, lang: str) -> str:
    """A date as a person says it on the phone: "10 December" ("10 दिसंबर"). The year only when it isn't obvious
    (more than about six months away); the full month name, because "Dec" is read letter by letter."""
    if d is None:
        return "-"
    year = f" {d.year}" if abs((d - date.today()).days) > 180 else ""
    return f"{d.day} {_HI_MONTHS[d.month - 1]}{year}" if lang == "hi" else f"{d.day} {d.strftime('%B')}{year}"


_HI_DAYS = ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार")
# Part of the day said with a 12-hour time; a 24-hour "21:40" is how a statement is printed, not how people talk.
_DAY_PARTS = {"en": ("at night", "in the morning", "in the afternoon", "in the evening", "at night"),
              "hi": ("रात", "सुबह", "दोपहर", "शाम", "रात"), "hinglish": ("raat", "subah", "dopahar", "shaam", "raat")}


def _clock(time: str, lang: str) -> str:
    """"21:40" -> "9:40 in the evening" / "शाम 9:40" / "shaam 9:40"; "" if there is no time."""
    try:
        h, m = (int(x) for x in time.split(":")[:2])
    except ValueError:
        return ""
    part = _DAY_PARTS.get(lang, _DAY_PARTS["en"])[0 if h < 4 else 1 if h < 12 else 2 if h < 16 else 3 if h < 21 else 4]
    hh = f"{h % 12 or 12}:{m:02d}"
    return f"{hh} {part}" if lang == "en" else f"{part} {hh}"


def _when(d: date, time: str, lang: str, today: date | None = None) -> str:
    """When something happened, as a caller would say it: "On Friday, 6 November, at 9:15 in the morning", or "Today,
    at 9:15 in the morning" / "Yesterday, ..." when `today` is given."""
    clock = _clock(time, lang) if time else ""
    rel = {0: ("Today", "आज", "Aaj"), 1: ("Yesterday", "कल", "Kal")}.get((today - d).days) if today else None
    if rel:
        word = rel[_L.get(lang, 0)]
        if lang == "hi":
            return word + (f" {clock} बजे" if clock else "") + ","
        if lang == "hinglish":
            return word + (f" {clock} baje" if clock else "") + ","
        return word + (f", at {clock}" if clock else "")
    if lang == "hi":
        return f"{_HI_DAYS[d.weekday()]}, {day(d, lang)} को" + (f" {clock} बजे" if clock else "") + ","
    if lang == "hinglish":
        return f"{d.strftime('%A')}, {day(d, lang)} ko" + (f" {clock} baje" if clock else "") + ","
    return f"On {d.strftime('%A')}, {day(d, lang)}" + (f", at {clock}" if clock else "")


def period_range(period: str, today: date) -> tuple[date, date] | None:
    return {"today": (today, today), "yesterday": (today - timedelta(days=1),) * 2,
            "last_7_days": (today - timedelta(days=6), today), "this_week": (today - timedelta(days=today.weekday()), today),
            "this_month": (today.replace(day=1), today), "last_30_days": (today - timedelta(days=29), today),
            "last_month": ((today.replace(day=1) - timedelta(days=1)).replace(day=1), today.replace(day=1) - timedelta(days=1)),
            }.get(period)


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


# ───────── answering ─────────


_KNOWN_TYPES = ("bsbda", "digital", "vikaas", "value", "platinum", "royale", "kisan", "swadesh", "aarambh")


# (en, hi, hinglish, feminine in Hindi) for the things a caller may have several of
_NOUNS = {"account": ("account", "अकाउंट", "account", False), "FD": ("FD", "FD", "FD", True),
          "loan": ("loan", "लोन", "loan", False), "credit card": ("credit card", "क्रेडिट कार्ड", "credit card", False),
          "debit card": ("debit card", "डेबिट कार्ड", "debit card", False)}
_ORD = {"en": ("first", "second", "third", "fourth", "fifth", "sixth"),
        "hi": (("पहला", "दूसरा", "तीसरा", "चौथा", "पाँचवाँ", "छठा"), ("पहली", "दूसरी", "तीसरी", "चौथी", "पाँचवीं", "छठी")),
        "hinglish": (("pehla", "doosra", "teesra", "chautha", "paanchva", "chhatha"), ("pehli", "doosri", "teesri", "chauthi", "paanchvi", "chhathi"))}


def _listing(items, lang: str, label, noun: str) -> str:
    """The caller's accounts / cards / FDs as one spoken sentence, so they can pick one: "One is your Digital account
    ending 4512, which is inactive, and the other is your Value account ending 4521." An inactive one is said as such."""
    en, hi, hinglish, fem = _NOUNS[noun]
    word = {"hi": hi, "hinglish": hinglish}.get(lang, en)
    parts = []
    for x in items:
        name = " ".join(p for p in (label(x), word) if p)
        inactive = getattr(x, "status", "") == "inactive"
        if lang == "hi":
            parts.append(f"{'आपकी' if fem else 'आपका'} {name}, जिसके आख़िरी चार अंक {x.last4} हैं" + (", जो अभी इनएक्टिव है" if inactive else ""))
        elif lang == "hinglish":
            parts.append(f"{'aapki' if fem else 'aapka'} {name}, jiske last 4 digits {x.last4} hain" + (", jo abhi inactive hai" if inactive else ""))
        else:
            parts.append(f"your {name} ending {x.last4}" + (", which is inactive" if inactive else ""))
    if len(parts) == 1:
        return {"hi": f"आपके पास {parts[0]}", "hinglish": f"Aapke paas {parts[0]}"}.get(lang, f"There's {parts[0]}")
    if len(parts) == 2:
        return {"hi": f"एक है {parts[0]}, और {'दूसरी' if fem else 'दूसरा'} है {parts[1]}",
                "hinglish": f"Ek hai {parts[0]}, aur {'doosri' if fem else 'doosra'} hai {parts[1]}"}.get(
            lang, f"One is {parts[0]}, and the other is {parts[1]}")
    if lang == "en":
        ords = _ORD["en"]
        said = [f"the {ords[i]} is {p}" for i, p in enumerate(parts[:6])]
    else:
        ords = _ORD[lang][1 if fem else 0]
        said = [f"{ords[i]} {'है' if lang == 'hi' else 'hai'} {p}" for i, p in enumerate(parts[:6])]
    joined = ", ".join(said[:-1]) + {"hi": ", और ", "hinglish": ", aur "}.get(lang, ", and ") + said[-1]
    return _cap(joined)


def pick_accounts(customer: Customer, hint: str, default_all: bool = False) -> tuple[list | None, str, list]:
    """Which account(s) the caller means, without the wording: (accounts, status, accounts to list in a question).
    status: ok | which (ask which one) | no_salary (asked for a salary account they don't have) | no_match.
    `default_all`: no account named means every account (searches like "UPI spend this week")."""
    accounts = customer.accounts
    h = hint.strip().lower()
    recognised = (h in ("all", "both", "every", "first", "second", "third") or "salary" in h
                  or any(ch.isdigit() for ch in h) or any(k in h for k in _KNOWN_TYPES))
    if len(accounts) == 1 or h in ("all", "both", "every") or (default_all and not recognised):
        return accounts, "ok", []
    if not recognised:
        return None, "which", accounts
    digits = "".join(ch for ch in h if ch.isdigit())
    if digits:
        picked = [a for a in accounts if a.number.endswith(digits)]
    elif "salary" in h:
        picked = [a for a in accounts if a.is_salary]
        if not picked:
            return None, "no_salary", accounts
    elif h in ("first", "second", "third"):
        i = ("first", "second", "third").index(h)
        picked = accounts[i:i + 1]
    else:
        picked = [a for a in accounts if a.type.lower() in h or h in a.type.lower()]
    if not picked:
        return None, "no_match", accounts
    if len(picked) > 1 and h not in ("all", "both"):
        return None, "which", picked
    return picked, "ok", []


def account_listing(accounts: list, lang: str) -> str:
    """"the first is your Value account ending 4521, and the second ..." for a which-account question."""
    return _listing(accounts, lang, lambda a: a.type, "account")


def _accounts(customer: Customer, hint: str, lang: str, default_all: bool = False):
    """The account(s) the caller means, or a question back when it's unclear (the wording for pick_accounts)."""
    picked, status, listed = pick_accounts(customer, hint, default_all)
    if status == "ok":
        return picked, None
    listing = account_listing(listed, lang)
    if status == "which":
        return None, PersonalAnswer([t("which", lang, n=len(listed), list=listing)], "clarify")
    if status == "no_salary":
        return None, PersonalAnswer([t("no_salary", lang), t("which", lang, n=len(listed), list=listing)], "clarify")
    return None, PersonalAnswer([t("no_match", lang, list=listing)], "clarify")


def _status(s: str, lang: str) -> str:
    return T["status_words"].get(lang, T["status_words"]["en"]).get(s, s)


def _acct(a: Account, lang: str, asked: str = "") -> str:
    """The account in words. `asked`: the caller's own word for it; "salary" is said back ("your salary account, the
    Value account ending 4521")."""
    key = "acct_salary" if asked == "salary" and a.is_salary else "acct"
    return t(key, lang, type=a.type, l4=a.last4)


def charges(c: Customer, q: PersonalQuery, lang: str, today: date) -> PersonalAnswer:
    """The charges taken in the last 90 days, each with its reason (before a charge review is offered)."""
    accounts, ask = _accounts(c, q.account, lang)
    if ask:
        return ask
    lines, fields = [], []
    for a in accounts:
        fields.append(f"account:{a.last4}:charges")
        recent = [x for x in a.charges if (today - x.date).days <= 90]
        if not recent:
            lines.append(t("no_charges", lang, acct=_acct(a, lang)))
        for ch in recent:
            name = CHARGE_NAMES.get(ch.type, (ch.type,) * 3)[_L.get(lang, 0)]
            lines.append(t("charge_line", lang, amt=money(ch.amount), date=day(ch.date, lang), what=name,
                           rev=" (since reversed)" if ch.reversed and lang != "hi" else (" (वापस हो चुका)" if ch.reversed else "")))
            if ch.type == "amb_shortfall" and a.amb_last_month is not None:
                lines.append(t("amb_charge_why", lang, last=money(a.amb_last_month), req=money(a.amb_required)))
    return PersonalAnswer(lines, fields=fields)


def note_text(x: Transaction, lang: str) -> str:
    """The bank's note on a transaction, in the caller's language ('' if none)."""
    if not x.note:
        return ""
    try:
        note = json.loads(x.note)
    except ValueError:
        return ""
    key = f"note_{note.get('key')}"
    if key not in T:
        return ""
    values = {k: (money(v) if isinstance(v, (int, float)) else v) for k, v in note.items() if k != "key"}
    if "due" in values:
        values["due"] = day(date.fromisoformat(values["due"]), lang)
    return _cap(t(key, lang, amt=money(x.amount), **values))


def _txn_line(x: Transaction, lang: str, acct4: str = "", today: date | None = None) -> str:
    """One transaction in words. The ending of the status table decides the verb: "paid" only after success."""
    tails = T["txn_tail"].get(lang, T["txn_tail"]["en"])
    desc = " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in x.description.split())  # "UPI transfer"
    desc = re.sub(r"\bPOS\b", "card", desc)  # "POS purchase" is statement jargon: a caller says "card purchase"
    returned = x.status == "failed" and bool(re.search(r"\breturned\b", desc))
    desc = re.sub(r"\s+(returned|failed|reversed)$", "", desc)  # "EMI auto-debit returned": the status is said once, below
    status = "returned" if returned else x.status
    tail = tails.get(status, tails["unknown"])[x.kind if x.kind in ("Debit", "Credit") else "Debit"]
    debit = x.kind != "Credit"
    at = x.channel in ("POS", "ECOM", "ATM")
    when, amt, who = _when(x.date, x.time, lang, today), money(x.amount), x.counterparty
    if lang == "hi":
        acct = f"आपके {acct4} वाले अकाउंट {'से' if debit else 'में'} " if acct4 else ""
        party = f"{who} {'पर' if at else 'को' if debit else 'से'} " if who else ""
        return f"{when} {acct}{party}₹{amt} का {desc} {'हुआ' if debit else 'आया'}{tail}।"
    if lang == "hinglish":
        acct = f"aapke account ending {acct4} {'se' if debit else 'mein'} " if acct4 else ""
        party = f"{who} {'par' if at else 'ko' if debit else 'se'} " if who else ""
        return f"{when} {acct}{party}₹{amt} ka {desc} {'hua' if debit else 'aaya'}{tail}."
    party = f" {'at' if at else 'to' if debit else 'from'} {who}" if who else ""
    acct = f" {'from' if debit else 'into'} your account ending {acct4}" if acct4 else ""
    first = desc.split()[0] if desc else ""
    vowel = first[:1].upper() in ("AEFHILMNORSX" if first.isupper() and len(first) > 1 else "AEIO")
    return f"{when}, there was {'an' if vowel else 'a'} {desc} of ₹{amt}{party}{acct}{tail}."


# ───────── searches and totals said as answers (PM review of call d48a5afe, 17 Nov) ─────────


_CHANNELS = {"upi": "UPI", "neft": "NEFT", "imps": "IMPS", "rtgs": "RTGS", "atm": "ATM", "nach": "NACH"}


def _numbered(lines: list[str], lang: str, last: bool = True) -> list[str]:
    """Several transactions read out one after another: "First, ... Second, ... Finally, ...", so the caller hears
    where each one starts and how many are left (PM review of call 9d31b6fd, 17 Nov). `last`: the list ends here."""
    if len(lines) < 2:
        return [_cap(x) for x in lines]
    words = _ORDINALS.get(lang, _ORDINALS["en"])
    out = []
    for i, line in enumerate(lines):
        word = words[-1] if last and i == len(lines) - 1 else words[i] if i < len(words) - 1 else ""
        out.append(f"{word}, {line[:1].lower() + line[1:] if lang != 'hi' else line}" if word else _cap(line))
    return out


_ORDINALS = {"en": ("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Finally"),
             "hi": ("पहला", "दूसरा", "तीसरा", "चौथा", "पाँचवाँ", "छठा", "सातवाँ", "आठवाँ", "नौवाँ", "और आख़िरी"),
             "hinglish": ("Pehla", "Doosra", "Teesra", "Chautha", "Paanchva", "Chhatha", "Saatva", "Aathva", "Nauva", "Aur aakhri")}


def _duplicates(c: Customer, lang: str, today: date) -> PersonalAnswer:
    for a in c.accounts:
        debits = [x for x in a.transactions if x.kind == "Debit" and x.status == "success" and (today - x.date).days <= 30]
        for i, x in enumerate(debits):
            for y in debits[i + 1:]:
                if x.amount == y.amount and x.counterparty == y.counterparty and x.date == y.date and x.counterparty:
                    return PersonalAnswer([t("dup_found", lang, amt=money(x.amount), who=x.counterparty, date=day(x.date, lang)),
                                           t("dispute_offer", lang)], fields=[f"account:{a.last4}:transactions"],
                                          offer={"ticket": "double_charge"})
    return PersonalAnswer([t("dup_none", lang)], fields=["accounts:transactions"])
