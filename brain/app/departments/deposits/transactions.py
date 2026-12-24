"""Deposits: the verified caller's transactions, too long for the holdings index.

Balances, deposits, loans and card statuses need no capability: they are already slots after verification
(agent/slots.holdings), so the one call can answer them directly.
"""

from app.agent.slots import Slots
from app.agent.capabilities import Capability, Context, Result, register
from app.services.content import phrase
from app.services.journeys import Step
from app.services.personal import PERIODS, _cap, _numbered, _txn_line, period_range
from app.services.personal import t as bank_line

MAX_ROWS = 10
_CHANNELS = {"upi", "imps", "neft", "pos", "ecom", "atm", "nach", "cash", "interest", "charge"}


async def transactions(ctx: Context, args: dict) -> Result:
    """The latest transactions of one account, filtered. Values become slots `txn.<n>.*`; the model reads only the
    kind, channel and status of each row (descriptions and counterparties can hold names: code says them)."""
    customer = ctx.customer
    if customer is None or not customer.accounts:
        return Result(status="not_found", note={"why": "no_account"})
    ref = str(args.get("account") or "").lower()
    if not ref and args.get("payee"):  # a payment to someone is looked for in every account, not asked "which account?"
        ref = "all"
    if ref == "all":  # "in both accounts": every account's rows, newest first, each naming its account (office B2, 22 Dec)
        pairs = [(a, t) for a in customer.accounts for t in a.transactions]
    elif not ref and len(customer.accounts) > 1:
        # Which account is asked by code, naming each by its last four digits, as cards ask which card (office A2,
        # 22 Dec: the model asked "the first or the second one?", which a caller can't answer by ear)
        names = [phrase("account.ending", ctx.lang).format(kind=a.type, l4=a.number[-4:]) for a in customer.accounts]
        text = phrase("account.which", ctx.lang).format(list=", or ".join(names[:4]))
        return Result(step=Step([text], "clarify"), note={"why": "which_account", "accounts": len(names)})
    else:
        ref = ref or "acct.1"
        try:
            account = customer.accounts[int(ref.rsplit(".", 1)[-1]) - 1]
        except (ValueError, IndexError):
            return Result(status="not_found", note={"why": "unknown_account", "account": ref})
        pairs = [(account, t) for t in account.transactions]
    if ref == "all":
        pairs.sort(key=lambda p: (p[1].date, p[1].time or ""), reverse=True)
    kind = str(args.get("kind") or "any").lower()
    channel = str(args.get("channel") or "").lower()
    payee, when = str(args.get("payee") or "").strip().lower(), str(args.get("when") or "").lower()
    span = period_range(when, ctx.settings.demo_today) if when in PERIODS else None
    try:
        count = max(1, min(int(args.get("count") or 5), MAX_ROWS))
    except (TypeError, ValueError):
        count = 5
    rows = [(a, t) for a, t in pairs
            if (kind not in ("credit", "debit") or t.kind.lower() == kind)
            and (channel not in _CHANNELS or t.channel.lower() == channel)
            and (not payee or payee in f"{t.counterparty} {t.description}".lower())
            and (not span or span[0] <= t.date <= span[1])][:count]
    s = Slots()
    for n, (a, t) in enumerate(rows, 1):
        k = f"txn.{n}"
        s.values.update({f"{k}.date": t.date, f"{k}.amount": float(t.amount), f"{k}.kind": t.kind.lower(),
                         f"{k}.channel": t.channel or "-", f"{k}.status": t.status,
                         f"{k}.desc": t.counterparty or t.description, f"{k}.account": a.number[-4:]})
        s.index.append(f"{k}: {t.kind.lower()}, {t.channel or 'other'}, {t.status}")
    facts = [f"{len(rows)} transaction(s) found on {ref} (filters: kind {kind}, channel {channel or 'any'})."]
    note = {"account": ref, "rows": len(rows), "kind": kind, "channel": channel}
    if not rows:
        return Result(status="not_found", slots=s, facts=facts, note=note)
    # Code says the rows with its own lines (amount, who, when, status; the account with "all"): the model summed them
    # up without amounts even when told not to (office conversation C2, 22-23 Dec), and this saves the second LLM call.
    several = ref == "all" and len(customer.accounts) > 1
    today = ctx.settings.demo_today
    lines = [_txn_line(t, ctx.lang, a.last4 if several else "", today) for a, t in rows]
    intro = bank_line("txn_merged_intro" if several else "txn_intro", ctx.lang, k=len(rows), l4=rows[0][0].last4)
    say = [intro, *_numbered(lines, ctx.lang)] if len(lines) > 1 else [_cap(lines[0])]
    return Result(slots=s, facts=facts + s.index, step=Step(say, "answered", fields=["account:transactions"]), note=note)


register(Capability(
    name="transactions", access="verified",
    what="The caller's latest transactions on one account, optionally only credits or debits, one channel, one payee or "
         "one period.",
    args='{"account": "acct.N only if the caller named one, all if they said both or all", "count": 5, "kind": "credit|debit|any", '
         '"channel": "upi|atm|neft|...|", "payee": "<in English letters>", "when": "today|yesterday|last_7_days|this_week|this_month|last_month|"}',
    run=transactions))
