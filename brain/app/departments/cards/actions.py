"""card_action: block (temporary or permanent), unblock, or switch a debit card's channels, for a verified caller.

The model only fills the request from the caller's words. Everything after that is the bank's card journey
(services/journeys.Journeys.action and services/actions.py), already tested on real calls:
- it asks "temporarily or permanently?" and "which card?" when the caller didn't say;
- it plans the change from the card's current state (already blocked, permanently blocked, nothing to change);
- it says the locked confirmation line naming the exact card, and leaves the question open;
- next turn, the caller's "yes" is read in code (services/conversation.py, the pending question), the bank update runs
  with an idempotency key, the state is read back, the audit event is written, and only then is "done" said with the
  reference number. A failure or an unconfirmed result is said as such and offers the card team.
So the model never executes, never confirms and never says an action was done (ADR 0041, τ-bench: policy-following by
a model is not reliable enough for card changes).
"""

import asyncio

from app.agent.capabilities import Capability, Context, Result, register
from app.services.actions import CONTROL_KEYS

TYPES = ("block", "unblock", "controls")
FRAUD_REASONS = ("lost", "stolen", "fraud", "misused", "not_with_me")


def to_fraud(args: dict) -> tuple[str, dict] | None:
    """A block because the card is out of the caller's hands is fraud first: it is blocked for good, recent spends are
    asked about and the fraud team is offered. However the model filed it, it ends in the same steps."""
    reason = str(args.get("reason") or "").lower().replace(" ", "_")
    if reason not in FRAUD_REASONS:
        return None
    kept = {k: args[k] for k in ("card", "last4", "block") if args.get(k)}
    return "report_fraud", {"what": "lost_card" if reason in ("lost", "stolen", "not_with_me") else "other", **kept}


def request(args: dict) -> dict:
    """The card request from the model's arguments. Any other type (replacement, limits, PIN...) is "other": code says it
    can't be done on this line and offers the card team."""
    kind = str(args.get("type") or "").lower()
    card = str(args.get("card") or "").lower()
    block = str(args.get("block") or "").lower()
    req = {"type": kind if kind in TYPES else "other", "card": card if card in ("debit", "credit") else "",
           "card_last4": "".join(ch for ch in str(args.get("last4") or "") if ch.isdigit())[-4:],
           "block": block if block in ("temporary", "permanent") else "",
           "department": "credit_cards" if card == "credit" else "debit_cards", "risk": [], "opened": False}
    for key in CONTROL_KEYS:
        value = str(args.get(key) or "").lower()
        if value in ("on", "off"):
            req[key] = value
    return req


async def card_action(ctx: Context, args: dict) -> Result:
    if ctx.customer is None or ctx.journeys is None or not ctx.session_id:
        return Result(status="unavailable", note={"why": "no verified call session"})
    req = request(args)
    step = await asyncio.to_thread(ctx.journeys.action, ctx.session_id, ctx.customer, req, ctx.lang)
    note = {"request": {k: v for k, v in req.items() if v and k not in ("risk", "opened", "department")},
            "outcome": step.outcome, "waiting_for": (step.pending or {}).get("kind")}
    return Result(step=step, note=note)


register(Capability(
    name="card_action", access="verified", kind="action", intent="action",
    what="Prepare a change to one of the caller's cards: block it (temporarily or permanently), unblock a temporarily "
         "blocked card, or switch a debit card's ATM, shop, online, tap-to-pay or international use on or off (credit "
         "cards: international only). Code asks which card or which kind of block if needed, and always asks the "
         "caller to confirm before anything changes. Not for limits, PIN or a replacement.",
    args='{"type": "block|unblock|controls", "card": "debit|credit|", "last4": "<digits if said>", '
         '"block": "temporary|permanent|", "reason": "lost|stolen|fraud|not_with_me|other|", '
         '"atm|pos|ecom|contactless|international": "on|off"}',
    run=card_action, redirect=to_fraud))
