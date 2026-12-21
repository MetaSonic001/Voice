"""Deposits: the verified caller's transactions, too long for the holdings index.

Balances, deposits, loans and card statuses need no capability: they are already slots after verification
(agent/slots.holdings), so the one call can answer them directly.
"""

from app.agent.slots import Slots
from app.agent.capabilities import Capability, Context, Result, register
from app.services.content import phrase

MAX_ROWS = 10
_CHANNELS = {"upi", "imps", "neft", "pos", "ecom", "atm", "nach", "cash", "interest", "charge"}


async def transactions(ctx: Context, args: dict) -> Result:
    """The latest transactions of one account, filtered. Values become slots `txn.<n>.*`; the model reads only the
    kind, channel and status of each row (descriptions and counterparties can hold names: code says them)."""
    customer = ctx.customer
    if customer is None or not customer.accounts:
        return Result(status="not_found", note={"why": "no_account"})
    ref = str(args.get("account") or "").lower()
    if ref == "all":  # "in both accounts": every account's rows, newest first, each naming its account (office B2, 22 Dec)
        pairs = [(a, t) for a in customer.accounts for t in a.transactions]
    elif not ref and len(customer.accounts) > 1:
        # Which account is asked by code, naming each by its last four digits, as cards ask which card (office A2,
        # 22 Dec: the model asked "the first or the second one?", which a caller can't answer by ear)
        names = [phrase("account.ending", ctx.lang).format(kind=a.type, l4=a.number[-4:]) for a in customer.accounts]
        text = phrase("account.which", ctx.lang).format(list=", or ".join(names[:4]))
        return Result(say=[text], outcome="clarify", note={"why": "which_account", "accounts": len(names)})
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
    try:
        count = max(1, min(int(args.get("count") or 5), MAX_ROWS))
    except (TypeError, ValueError):
        count = 5
    rows = [(a, t) for a, t in pairs
            if (kind not in ("credit", "debit") or t.kind.lower() == kind)
            and (channel not in _CHANNELS or t.channel.lower() == channel)][:count]
    s = Slots()
    for n, (a, t) in enumerate(rows, 1):
        k = f"txn.{n}"
        s.values.update({f"{k}.date": t.date, f"{k}.amount": float(t.amount), f"{k}.kind": t.kind.lower(),
                         f"{k}.channel": t.channel or "-", f"{k}.status": t.status,
                         f"{k}.desc": t.counterparty or t.description, f"{k}.account": a.number[-4:]})
        s.index.append(f"{k}: {t.kind.lower()}, {t.channel or 'other'}, {t.status}")
    facts = [f"{len(rows)} transaction(s) found on {ref} (filters: kind {kind}, channel {channel or 'any'})."]
    return Result(status="ok" if rows else "not_found", slots=s, facts=facts + s.index,
                  note={"account": ref, "rows": len(rows), "kind": kind, "channel": channel})


register(Capability(
    name="transactions", access="verified",
    what="The caller's latest transactions on one account, optionally only credits or debits, or one channel.",
    args='{"account": "acct.N only if the caller named one, all if they said both or all", "count": 5, "kind": "credit|debit|any", '
         '"channel": "upi|atm|neft|...|"}',
    run=transactions))
