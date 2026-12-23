"""Sales: the caller wants to open or apply for something. The products themselves are answered by their own departments;
here the caller is offered a call back from the sales team (request_callback), booked after a yes.

Playbook: brain/content/departments/sales/playbook.md
"""

import asyncio

from app.agent.capabilities import Capability, Context, Result, register as register_capability
from app.agent.departments import Department, register

PRODUCTS = ("account", "card", "loan", "deposit", "investment", "insurance")


async def request_callback(ctx: Context, args: dict) -> Result:
    if ctx.journeys is None:
        return Result(status="unavailable", note={"why": "no call session"})
    product = str(args.get("product") or "").lower()
    product = product if product in PRODUCTS else ""
    step = await asyncio.to_thread(ctx.journeys.lead_offer, ctx.lang, product not in ("", "account"), product)
    return Result(step=step, note={"product": product})


register_capability(Capability(
    name="request_callback", access="public", kind="action", intent="new_customer",
    what="Offer a call back from the sales team to open or apply for something. Code asks and books it after their yes.",
    args='{"product": "account|card|loan|deposit|investment|insurance"}', run=request_callback))

DEPARTMENT = register(Department(
    name="sales",
    about="they ask to open or apply for something now, or want someone to call them about it, or advice on what to buy",
    capabilities=("request_callback", "kb_search", "connect_person"),
    team="sales",
))
