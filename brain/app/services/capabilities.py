"""Capabilities: the bank operations an authored journey may use (ADR 0035). Engineering owns them; the product manager
composes them on /journeys.

A capability fetches or changes something and returns named, typed outputs. It decides HOW the values are fetched,
WHO may get them (`needs_verification`) and whether the caller must say yes first (`consent`), and how a failure looks
(`statuses`). The flow engine (services/flows.py) enforces those rules every time the capability is used, wherever it is
used. Wording is never decided here: the flow picks what to say from the outputs.

Computation stays in code ("fat" capabilities): which account the caller means, which hold matches the amount said, how
a card change is planned. The flow decides what is said, in what order, when to clarify and when to hand over.

Every capability has a `simulate` mode for draft tests: it reads the synthetic customer and never changes anything.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from app.domain import Customer
from app.services import actions as card_actions
from app.services.personal import account_listing, hold_reason, pick_accounts

KINDS = ("text", "number", "money", "count", "flag", "status", "sentence", "list", "object")
# what each kind can be compared with in a condition (the editor offers only these)
OPERATORS = {
    "text": ("is", "is_not", "contains", "exists", "missing"),
    "status": ("is", "is_not", "in"),
    "number": ("is", "gt", "gte", "lt", "lte"),
    "money": ("is", "gt", "gte", "lt", "lte"),
    "count": ("is", "gt", "gte", "lt", "lte"),
    "flag": ("is_true", "is_false"),
    "sentence": ("exists", "missing"),
    "list": ("empty", "not_empty", "count_is", "count_gt"),
    "object": ("exists", "missing"),
}


@dataclass(frozen=True)
class Field:
    name: str
    kind: str
    label: str  # readable name the editor shows ("Hold amount")
    about: str = ""
    values: tuple = ()  # for kind "status": the possible values
    fields: tuple = ()  # for kind "list" / "object": the fields of each item

    def to_dict(self) -> dict:
        out = {"name": self.name, "kind": self.kind, "label": self.label, "about": self.about,
               "operators": list(OPERATORS[self.kind])}
        if self.values:
            out["values"] = list(self.values)
        if self.fields:
            out["fields"] = [f.to_dict() for f in self.fields]
        return out


@dataclass
class RunContext:
    """What a capability (and the flow engine) can see for one turn."""
    lang: str
    customer: Customer | None
    request: dict  # what the caller asked, as understood (topic, detail, account, amount, ...)
    today: date
    simulate: bool = False  # a draft test: read the synthetic customer, never change anything
    session_id: str | None = None
    services: object = None  # services/journeys.Journeys in a live call: bank, auth, audit (None in tests)
    caller: dict = field(default_factory=dict)  # verified, language, segment


@dataclass(frozen=True)
class Capability:
    id: str
    name: str
    about: str
    kind: str  # read | action
    needs_verification: bool
    consent: bool  # only on the "yes" path of a question that confirms exactly this capability
    inputs: tuple  # Field: values the flow passes in (args), usually from the request
    outputs: tuple  # Field
    statuses: dict  # status value -> what it means (failures included)
    discloses: str  # what is revealed to the caller when its outputs are spoken (for the audit)
    run: Callable[[RunContext, dict], dict] = field(repr=False, default=None)
    item_disclosure: str = ""  # audit key for one spoken item, e.g. "account:{last4}:balance"
    simulate: Callable[[RunContext, dict], dict] | None = field(repr=False, default=None)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "about": self.about, "kind": self.kind,
                "needs_verification": self.needs_verification, "consent": self.consent,
                "inputs": [f.to_dict() for f in self.inputs], "outputs": [f.to_dict() for f in self.outputs],
                "statuses": self.statuses, "discloses": self.discloses}

    def call(self, ctx: RunContext, args: dict) -> dict:
        fn = self.simulate if ctx.simulate and self.simulate else self.run
        return fn(ctx, args)


# ───────── account balances ─────────

_ACCOUNT = (
    Field("type", "text", "Account type", "The savings variant: Value, Digital, Royale..."),
    Field("last4", "text", "Last 4 digits"),
    Field("is_salary", "flag", "Is the salary account"),
    Field("inactive", "flag", "Is inactive", "An inactive account: its balance is not money the caller can use."),
    Field("balance", "money", "Balance", "The ledger balance."),
    Field("available", "money", "Available amount", "What the caller can use now (balance minus holds)."),
    Field("has_hold", "flag", "Has money on hold"),
    Field("hold_amount", "money", "Hold amount"),
    Field("hold_reason", "text", "Hold reason", "Why the money is held, in the caller's language."),
)


def _account_out(a, lang: str) -> dict:
    return {"type": a.type, "last4": a.last4, "is_salary": bool(a.is_salary), "inactive": a.status == "inactive",
            "balance": a.balance, "available": a.available if a.available is not None else a.balance,
            "has_hold": bool(a.hold_amount), "hold_amount": a.hold_amount or 0,
            "hold_reason": hold_reason(a.hold_reason, lang) if a.hold_amount else ""}


def _balances(ctx: RunContext, args: dict) -> dict:
    c = ctx.customer
    picked, status, listed = pick_accounts(c, str(args.get("account") or ""), default_all=True)
    holds = [a for a in c.accounts if a.hold_amount]
    amount = float(args.get("amount") or 0)
    match = [a for a in holds if amount and abs(a.hold_amount - amount) <= 1] or (holds if len(holds) == 1 else [])
    out = {"status": status, "accounts": [_account_out(a, ctx.lang) for a in picked or []],
           "account_count": len(picked or []), "choices_count": len(listed),
           "choices": account_listing(listed, ctx.lang) if listed else "",
           "holds_count": len(holds), "hold_match": _account_out(match[0], ctx.lang) if len(match) == 1 else None,
           "all_accounts": [_account_out(a, ctx.lang) for a in c.accounts]}
    out["disclosed"] = [f"account:{a['last4']}:balance" for a in out["accounts"]]
    return out


ACCOUNT_BALANCES = Capability(
    id="account_balances", name="Get account balances",
    about="The caller's savings accounts with balance, available amount and any money on hold. Works out which account "
          "the caller means from their words (\"my salary account\", \"ending 4521\", \"both\").",
    kind="read", needs_verification=True, consent=False,
    inputs=(Field("account", "text", "Account the caller named", "Their word for it: salary, 4521, digital, both..."),
            Field("amount", "money", "Amount the caller mentioned", "To find the hold they mean.")),
    outputs=(Field("status", "status", "Result", values=("ok", "which", "no_salary", "no_match")),
             Field("accounts", "list", "Accounts asked about", fields=_ACCOUNT),
             Field("account_count", "count", "Number of accounts asked about"),
             Field("choices_count", "count", "Number of accounts to choose from"),
             Field("choices", "sentence", "Accounts to choose from, as said", "Ready to say in a which-account question."),
             Field("holds_count", "count", "Accounts with money on hold"),
             Field("hold_match", "object", "The hold the caller means", "The one matching the amount said, or the only "
                                                                      "hold. Missing when unclear.", fields=_ACCOUNT),
             Field("all_accounts", "list", "All accounts", fields=_ACCOUNT)),
    statuses={"ok": "Found the account(s) the caller means.", "which": "Several accounts fit: ask which one.",
              "no_salary": "Asked for a salary account, but none is marked as salary.",
              "no_match": "No account matches what the caller said."},
    discloses="Balance, available amount and holds of the accounts that are spoken about.",
    run=_balances, simulate=_balances, item_disclosure="account:{last4}:balance",
)


# ───────── cards: plan a change, then make it ─────────

def _card_plan(ctx: RunContext, args: dict) -> dict:
    req = {"type": args.get("type") or "block", "card": args.get("card") or "", "card_last4": args.get("card_last4") or "",
           "block": args.get("block") or ""}
    plan, text, needs_card = card_actions.plan(ctx.customer, req, ctx.lang)
    if plan:
        status = "ready"
    elif needs_card:
        status = "needs_card"
    elif not card_actions._cards(ctx.customer):
        status = "no_cards"
    else:
        status = "not_possible"
    out = {"status": status, "action": plan.action if plan else "", "card_kind": plan.kind if plan else "",
           "card_last4": plan.last4 if plan else "",
           "card_label": card_actions.card_label(plan.kind, plan.variant, plan.last4, ctx.lang) if plan else "",
           "message": text if not plan else "", "question": text if plan else "",
           "plan": plan.to_dict() if plan else None}
    return out


CARD_PLAN = Capability(
    id="card_plan", name="Plan a card change",
    about="Works out which card the caller means and what would change (temporary block, permanent block, unblock). "
          "Changes nothing: use it before asking the caller to confirm.",
    kind="read", needs_verification=True, consent=False,
    inputs=(Field("type", "status", "What to do", values=("block", "unblock")),
            Field("card", "status", "Card type", values=("", "debit", "credit")),
            Field("card_last4", "text", "Card last 4 digits"),
            Field("block", "status", "Block type", values=("", "temporary", "permanent"))),
    outputs=(Field("status", "status", "Result", values=("ready", "needs_card", "not_possible", "no_cards")),
             Field("action", "status", "Planned change", values=("temp_block", "block", "unblock")),
             Field("card_label", "text", "Card, as said", "\"your Zenith credit card ending 6712\""),
             Field("card_last4", "text", "Card last 4 digits"),
             Field("question", "sentence", "Confirmation question, as worded by the card rules"),
             Field("message", "sentence", "Why it can't be done, or which card, as worded by the card rules"),
             Field("plan", "object", "The planned change (passed to Change a card)")),
    statuses={"ready": "One card found; the change can be confirmed.", "needs_card": "Ask which card.",
              "not_possible": "Already in that state, or not allowed on a call.", "no_cards": "The caller has no cards."},
    discloses="Card type and last 4 digits.",
    run=_card_plan, simulate=_card_plan,
)


def _card_change(ctx: RunContext, args: dict) -> dict:
    plan = card_actions.CardAction(**args["plan"])
    j = ctx.services
    done, text, record = card_actions.execute(j.bank, ctx.customer, plan, ctx.lang)
    j.auth.invalidate(ctx.session_id)  # the next read must see the change
    j.audit.event(ctx.session_id, "card_action", action=plan.action, card=f"{plan.kind} ending {plan.last4}",
                  changes=plan.changes, done=done, reference=record.get("reference"), error=record.get("error"),
                  via="journey flow")
    status = "done" if done else "unconfirmed" if record.get("unconfirmed") or "after" in record else "failed"
    return {"status": status, "reference": record.get("reference") or "", "message": text}


def _card_change_simulated(ctx: RunContext, args: dict) -> dict:
    plan = card_actions.CardAction(**args["plan"])
    ref = f"SIM-{uuid.uuid4().hex[:6].upper()}"
    label = card_actions.card_label(plan.kind, plan.variant, plan.last4, ctx.lang)
    text = f"{card_actions.w(f'done_{plan.action}', ctx.lang, card=label)} {card_actions.w('reference', ctx.lang, ref=ref)}"
    return {"status": "done", "reference": ref, "message": text}


CARD_CHANGE = Capability(
    id="card_change", name="Change a card",
    about="Makes the planned card change at the bank and reads it back. Only after the caller said yes to exactly this "
          "change. In a draft test nothing is changed: it answers as if it worked.",
    kind="action", needs_verification=True, consent=True,
    inputs=(Field("plan", "object", "The planned change (from Plan a card change)"),),
    outputs=(Field("status", "status", "Result", values=("done", "failed", "unconfirmed")),
             Field("reference", "text", "Reference number"),
             Field("message", "sentence", "What happened, as worded by the card rules")),
    statuses={"done": "Changed and read back from the bank.", "failed": "The bank refused or failed: offer the card team.",
              "unconfirmed": "Sent, but no answer: never say it worked or failed; offer the card team."},
    discloses="Nothing new.",
    run=_card_change, simulate=_card_change_simulated,
)


REGISTRY = {c.id: c for c in (ACCOUNT_BALANCES, CARD_PLAN, CARD_CHANGE)}

# Fields every flow can read, besides what capabilities return.
REQUEST_FIELDS = (
    Field("topic", "status", "Topic asked about", values=("balance", "transactions", "account", "charges", "fd", "loan",
                                                           "credit_card", "debit_card", "summary", "other")),
    Field("detail", "text", "What exactly was asked", "available_only (what can I use), hold_why (why is money held), "
                                                      "hold_check (was it deducted)..."),
    Field("account", "text", "Account the caller named", "Their own word for it: salary, 4521, both..."),
    Field("amount", "money", "Amount the caller mentioned"),
    Field("card", "status", "Card type the caller named", values=("", "debit", "credit")),
    Field("card_last4", "text", "Card last 4 digits the caller said"),
    Field("block", "status", "Block type the caller asked for", values=("", "temporary", "permanent")),
    Field("question", "text", "The caller's request, in their words (redacted)"),
)
CALLER_FIELDS = (
    Field("verified", "flag", "Caller is verified"),
    Field("language", "status", "Caller's language", values=("en", "hi", "hinglish")),
)


def catalogue() -> dict:
    """Everything the editor offers: capabilities, and the request and caller fields."""
    return {"capabilities": [c.to_dict() for c in REGISTRY.values()],
            "request": [f.to_dict() for f in REQUEST_FIELDS], "caller": [f.to_dict() for f in CALLER_FIELDS],
            "operators": {k: list(v) for k, v in OPERATORS.items()}}
