"""Problems and requests that end with a reference number, for every department that can have one.

report_problem: services/journeys.issue looks the payment up from what the caller said (never a guess), says what the
bank's records show and offers to raise it with the right team. Raised only after a yes.
request_status: the caller's open complaints, disputes and requests of the last 30 days, this call's included.
"""

import asyncio

from app.agent.capabilities import Capability, Context, Result, register
from app.agent.slots import Slots
from app.departments.common import payment_query
from app.services.journeys import ISSUES


async def report_problem(ctx: Context, args: dict) -> Result:
    if ctx.customer is None or ctx.journeys is None:
        return Result(status="unavailable", note={"why": "no verified call session"})
    kind = str(args.get("type") or "").lower()
    kind = kind if kind in ISSUES else "service_complaint"
    query = payment_query(args, ctx.question)
    if kind == "service_complaint":  # the ticket says what it is about
        query.keyword = str(args.get("about") or "")[:120]
    step = await asyncio.to_thread(ctx.journeys.issue, ctx.session_id, ctx.customer, kind, query, ctx.lang)
    return Result(step=step, note={"type": kind, "outcome": step.outcome})


async def request_status(ctx: Context, args: dict) -> Result:
    if ctx.customer is None or ctx.journeys is None:
        return Result(status="unavailable", note={"why": "no verified call session"})
    rows = (await asyncio.to_thread(ctx.journeys.desk.open_requests, ctx.customer.cif, 30))[:3]
    if not rows:
        return Result(facts=["No open complaint, dispute or request in the last 30 days."], note={"rows": 0})
    slots = Slots({f"req.{i}.ref": r["id"] for i, r in enumerate(rows, 1)})
    facts = [f"req.{i}: {r['kind'].replace('_', ' ')} about {r['category'].replace('_', ' ')}, registered and still open"
             for i, r in enumerate(rows, 1)]
    return Result(slots=slots, facts=[*facts, "Newest first. Say the reference with {req.1.ref}."], note={"rows": len(rows)})


register(Capability(
    name="report_problem", access="verified", kind="action", intent="issue",
    what="Look into a problem and offer to raise it with the right team, with a reference number. Code says what the "
         "records show and asks before raising anything.",
    args='{"type": "atm_cash_not_dispensed|payment_failed_debited|transfer_not_received|double_charge|charge_review|'
         'service_complaint", "amount": <number>, "payee": "<in English letters>", "when": "<as in transactions>", '
         '"about": "<a complaint in a few English words>"}',
    run=report_problem))

register(Capability(
    name="request_status", access="verified", intent="personal",
    what="The caller's open complaints, disputes and requests.", args="{}", run=request_status))
