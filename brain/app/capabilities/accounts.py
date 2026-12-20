"""Accounts department: the verified caller's own data that is too long for the holdings index (transactions).

Balances, deposits, loans and card statuses need no capability: they are already slots after verification
(agent/slots.holdings), so the one call can answer them directly.
"""

from app.agent.slots import Slots
from app.capabilities.registry import Capability, Context, Result, register

MAX_ROWS = 10
_CHANNELS = {"upi", "imps", "neft", "pos", "ecom", "atm", "nach", "cash", "interest", "charge"}


async def transactions(ctx: Context, args: dict) -> Result:
    """The latest transactions of one account, filtered. Values become slots `txn.<n>.*`; the model reads only the
    kind, channel and status of each row (descriptions and counterparties can hold names: code says them)."""
    customer = ctx.customer
    if customer is None or not customer.accounts:
        return Result(status="not_found", note={"why": "no_account"})
    ref = str(args.get("account") or "acct.1")
    try:
        account = customer.accounts[int(ref.rsplit(".", 1)[-1]) - 1]
    except (ValueError, IndexError):
        return Result(status="not_found", note={"why": "unknown_account", "account": ref})
    kind = str(args.get("kind") or "any").lower()
    channel = str(args.get("channel") or "").lower()
    try:
        count = max(1, min(int(args.get("count") or 5), MAX_ROWS))
    except (TypeError, ValueError):
        count = 5
    rows = [t for t in account.transactions
            if (kind not in ("credit", "debit") or t.kind.lower() == kind)
            and (channel not in _CHANNELS or t.channel.lower() == channel)][:count]
    s = Slots()
    for n, t in enumerate(rows, 1):
        k = f"txn.{n}"
        s.values.update({f"{k}.date": t.date, f"{k}.amount": float(t.amount), f"{k}.kind": t.kind.lower(),
                         f"{k}.channel": t.channel or "-", f"{k}.status": t.status,
                         f"{k}.desc": t.counterparty or t.description})
        s.index.append(f"{k}: {t.kind.lower()}, {t.channel or 'other'}, {t.status}")
    facts = [f"{len(rows)} transaction(s) found on {ref} (filters: kind {kind}, channel {channel or 'any'})."]
    return Result(status="ok" if rows else "not_found", slots=s, facts=facts + s.index,
                  note={"account": ref, "rows": len(rows), "kind": kind, "channel": channel})


register(Capability(
    name="transactions", department="accounts", access="verified",
    what="The caller's latest transactions on one account, optionally only credits or debits, or one channel.",
    args='{"account": "acct.1", "count": 5, "kind": "credit|debit|any", "channel": "upi|atm|neft|...|"}',
    run=transactions))
