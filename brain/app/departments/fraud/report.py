"""report_fraud: something has happened to the caller's card, money or codes. The model says what and passes the details;
services/journeys.fraud does the steps, the same ones on both engines."""

import asyncio
import re

from app.agent.capabilities import Capability, Context, Result, register
from app.departments.common import payment_query
from app.services.content import phrase
from app.services.guard import asks_for_team, asks_how, risk_flags

KINDS = ("lost_card", "unrecognised_debit", "otp_shared")
# Not a report: the card is back, or they ask what something costs. The model reads these; the net stays out of its way.
_NO_REPORT = re.compile(r"\b(found|unblock|mil ga(ya|yi)|charges?\s+(for|of)|fees?|cost|kitna lag\w*)\b|मिल गय[ाी]|अनब्लॉक|फीस|फ़ीस|"
                        r"कितना लग", re.I)


def screen(question: str) -> tuple[str, dict] | None:
    """Words that report one of these three as having happened. Not a question about how it works, and not a request to
    be put through to the fraud team. Anything vaguer ("is this message from you?") is the model's to understand."""
    flags = [r for r in risk_flags(question) if r in KINDS]
    if not flags or _NO_REPORT.search(question) or asks_how(question) or asks_for_team(question, ["human"]):
        return None
    return "report_fraud", {"what": flags[0]}


def _risks(args: dict, question: str) -> list[str]:
    said = str(args.get("what") or "")
    return list(dict.fromkeys([said] * (said in KINDS) + [r for r in risk_flags(question) if r in KINDS])) or ["fraud_other"]


def intro(args: dict, lang: str, state) -> tuple[str, str]:
    """The report never waits for the security check: it is acknowledged first, and the fraud team is one sentence away."""
    what = str(args.get("what") or "")
    state.mark("fraud_opened")
    return phrase(f"core.fraud_open_{what}" if what in KINDS else "core.fraud_first", lang), phrase("core.fraud_team_option", lang)


async def report_fraud(ctx: Context, args: dict) -> Result:
    if ctx.customer is None or ctx.journeys is None:
        return Result(status="unavailable", note={"why": "no verified call session"})
    card, block = str(args.get("card") or "").lower(), str(args.get("block") or "").lower()
    req = {"risk": _risks(args, ctx.question), "card": card if card in ("debit", "credit") else "",
           "card_last4": "".join(ch for ch in str(args.get("last4") or "") if ch.isdigit())[-4:],
           "block": block if block in ("temporary", "permanent") else "", "no_block": args.get("dont_block") is True,
           "opened": "fraud_opened" in ctx.state.done, "department": "fraud"}
    ctx.state.mark("fraud_opened")
    step = await asyncio.to_thread(ctx.journeys.fraud, ctx.session_id, ctx.customer, req, payment_query(args, ctx.question), ctx.lang)
    return Result(step=step, note={"risk": req["risk"], "outcome": step.outcome})


register(Capability(
    name="report_fraud", access="verified", kind="action", intent="fraud",
    what="Start the fraud steps: protect the card, find the payment, raise a dispute, bring in the fraud team. Code says "
         "each step and asks before anything changes.",
    args='{"what": "lost_card|unrecognised_debit|otp_shared|other", "card": "debit|credit|", "last4": "<if said>", '
         '"block": "temporary if only misplaced|", "dont_block": true if they refuse a block, "amount": <number>, '
         '"payee": "<in English letters>", "when": "<as in transactions>"}',
    run=report_fraud, intro=intro, bank_down=lambda journeys, lang: journeys.fraud_bank_down(lang)))
