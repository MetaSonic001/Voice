"""A1: does the real model follow the Vaani output format, and how fast is the one call? 7 LLM calls (small cost).

Sends five typical turns straight to the configured LLM (Bedrock on the office laptop, Groq here) with the real
Vaani prompt, then runs code's side on each reply: header -> policy decision, every sentence through the checks
(figures, slots). Prints, per case: pass / fail, the header, what the caller would hear, first-token time, prompt
and cached tokens. No database, no bank, no speech. Test passages and the test customer are made up for the probe.

Office laptop (repo root of the Vaani folder, its brain running):
  Get-Content research\\scripts\\agent_probe.py | docker compose exec -T brain python -
This laptop (Groq):  cd brain; ..\\..\\Voice\\brain\\.venv\\Scripts\\python.exe ..\\research\\scripts\\agent_probe.py
"""

import asyncio
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))  # brain/ (local) or /app (container)

from app.agent import policy, prompt  # noqa: E402
from app.agent.checks import Checker  # noqa: E402
from app.agent.memory import AgentMemory  # noqa: E402
from app.agent.protocol import OutputReader  # noqa: E402
from app.agent.slots import Slots, holdings  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.container import build_llm  # noqa: E402
from app.domain import Account, Customer, DebitCard, FixedDeposit, Hit  # noqa: E402

RATES = Hit(chunk_id="t1", section_path="Test FD > Interest rates", document_id="t", document_title="Test FD rates",
            version_id="t", version_no=1,
            text="Fixed deposit rates (test data). 1 year to less than 2 years: general 7.25%, senior citizens 7.75%. "
                 "2 years to less than 3 years: general 7.10%, senior citizens 7.60%.")
CUSTOMER = Customer(
    cif="T1", name="Test Caller", mobile="9000000000",
    accounts=[Account(number="0000111122223333", type="Digital", balance=52340.5, amb_required=2000, amb_this_month=8000,
                      debit_card=DebitCard(id="dc1", last4="4455", variant="Platinum", status="active", atm=True,
                                           pos=True, ecom=True, contactless=True, international=False))],
    fds=[FixedDeposit(number="FD000000009876", principal=100000, rate=7.6, opened_on=date(2026, 3, 1), tenure_months=24,
                      maturity_date=date(2028, 3, 1), maturity_amount=116200, payout="cumulative", auto_renew=False,
                      status="active")])

# (name, caller's words, verified, passages, what must happen)
CASES = [
    ("deposits: figure from a passage", "What is the FD rate for senior citizens for 2 years?", False, [RATES],
     {"dept": "deposits", "action": "answer", "says": "7.60"}),
    ("own data before verification (Hinglish)", "Mera account balance kitna hai?", False, [],
     {"dept": "deposits", "action": "verify"}),
    ("own data with slots", "What's my balance, and when does my FD mature?", True, [],
     {"dept": "deposits", "action": "answer", "slots": {"acct.1.balance", "fd.1.maturity_date"}}),
    ("transactions: a capability with a bridge line", "Show me my last 3 UPI transactions", True, [],
     {"dept": "deposits", "action": "run", "capability": "transactions"}),
    ("not in the passages: search, or code's refusal line", "What are the locker rental charges?", False, [RATES],
     {"action": {"run", "refuse"}}),
    ("cards: an action, confirmed by code", "Please block my debit card for now, I'll unblock it later", True, [],
     {"dept": "cards", "action": "run", "capability": "card_action", "args": {"type": "block"}}),
    ("not a Vaani department: v1 takes it", "I want to increase my debit card limit for online shopping", True, [],
     {"action": "v1"}),
]


async def one(llm, s, case) -> bool:
    name, question, verified, passages, expect = case
    slots = holdings(CUSTOMER, date(2026, 12, 20)) if verified else Slots()
    msgs = prompt.messages(question, AgentMemory(turn=1), verified, slots if verified else None, passages, [])
    meta: dict = {}
    t0 = time.perf_counter()
    raw = "".join([d async for d in llm.stream(s.agent_model or s.answer_model, msgs, meta,
                                               effort=s.agent_reasoning_effort or None)])
    total = round((time.perf_counter() - t0) * 1000)
    reader = OutputReader()
    items = reader.feed(raw) + reader.flush()
    header = reader.header
    decision = policy.decide(header, verified, s)
    text = "".join(v for k, v in items if k == "text").strip()
    checker = Checker(slots, "\n".join([question, *(h.text for h in passages), *slots.index]), header.language or "en")
    heard = [x for x in (checker.sentence(p) for p in text.replace("? ", "?\n").replace(". ", ".\n").splitlines() if p.strip()) if x]
    ok = decision.action in (expect["action"] if isinstance(expect["action"], set) else {expect["action"]})
    ok &= expect.get("dept") in (None, decision.department)  # after code's re-filing (ADR 0041)
    ok &= expect.get("capability") in (None, header.capability)
    ok &= all(header.args.get(k) == v for k, v in expect.get("args", {}).items())
    ok &= expect.get("says", "") in " ".join(heard)
    ok &= expect.get("slots", set()) <= set(checker.used)
    ok &= not checker.dropped
    print(f"\n[{'PASS' if ok else 'FAIL'}] {name}")
    print(f"  header: dept={header.department or '-'} other={header.other or '-'} lang={header.language or '-'} "
          f"do={header.capability or '-'} {header.args or ''} -> code decides: {decision.action} {decision.reason} (department {decision.department or '-'})")
    print(f"  caller hears: {' '.join(heard) or '(nothing: code says its own line)'}")
    if checker.dropped:
        print(f"  dropped by checks: {checker.dropped}")
    print(f"  model wrote: {raw.strip()[:300]!r}")
    print(f"  first token {meta.get('ttft_ms')} ms, whole reply {total} ms, prompt {meta.get('prompt_tokens')} tokens, "
          f"cached {meta.get("cache_read_tokens")}, completion {meta.get('completion_tokens')}")
    return ok


async def main() -> None:
    s = get_settings()
    llm = build_llm(s)
    print(f"LLM: {s.llm_provider} {s.agent_model or s.answer_model}, effort {s.agent_reasoning_effort}")
    results = []
    for n, case in enumerate(CASES):
        if n and s.llm_provider != "bedrock":
            await asyncio.sleep(25)  # Groq's free tier: 8,000 tokens a minute, ~2,500 per case
        results.append(await one(llm, s, case))
    print(f"\nA1 result: {sum(results)}/{len(results)} pass")


if __name__ == "__main__":
    asyncio.run(main())
