"""Route test: ConverseStream vs the Responses API, the same 7 A1 turns on each, alternating, twice (28 LLM calls).

Decides whether streamed replies stay on the Responses API (BEDROCK_STREAM_API=responses, 22 Dec) or go back to
ConverseStream. Same model, same prompt, no hedging (one request per turn, so the timings are the route's own). Per
route: pass count, median and worst first token, median whole reply, cached tokens. Run twice in opposite order so
neither route always goes first (the first call of a run pays for filling the cache).

Office laptop (repo root of the Vaani folder, its brain running):
  Get-Content research\\scripts\\route_probe.py | docker compose exec -T brain python -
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

# The bank's own rate card (Sample Questions/Knowledge Base, 23 Apr 2026), as the brain stores it: since 22 Dec every
# question asks about something the knowledge base really holds, so a refusal is always a fault.
RATES = Hit(chunk_id="t1", document_id="t", document_title="Rates at a glance 23 Apr 2026", version_id="t", version_no=1,
            section_path="Term Deposits \u203a Domestic \u203a Term Deposits (All Maturities) \u203a Rate of Interest "
                         "\u203a Interest Rate",
            text="Tenure: 15 Months 1 Day to 18 Months | Less than 3 Crore (Callable) / Regular: 7.00% | "
                 "Less than 3 Crore (Callable) / Senior citizen: 7.50%\n"
                 "Tenure: 18 Months 1 Day to 24 Months | Less than 3 Crore (Callable) / Regular: 7.00% | "
                 "Less than 3 Crore (Callable) / Senior citizen: 7.50%\n"
                 "Tenure: 24 Months 1 Day to 30 Months | Less than 3 Crore (Callable) / Regular: 7.10% | "
                 "Less than 3 Crore (Callable) / Senior citizen: 7.60%")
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
     {"dept": "deposits", "action": "answer", "says": "7.50"}),  # the row that ends at 24 months
    ("own data before verification (Hinglish)", "Mera account balance kitna hai?", False, [],
     {"dept": "deposits", "action": "verify"}),
    ("own data with slots", "What's my balance, and when does my FD mature?", True, [],
     {"dept": "deposits", "action": "answer", "slots": {"acct.1.balance", "fd.1.maturity_date"}}),
    ("transactions: a capability with a bridge line", "Show me my last 3 UPI transactions", True, [],
     {"dept": "deposits", "action": "run", "capability": "transactions"}),
    ("in the KB but not in these passages: search", "What is the minimum amount for a recurring deposit?", False,
     [RATES], {"action": "run", "capability": "kb_search"}),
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
    import contextlib
    import io
    import statistics

    from app.adapters.bedrock import BedrockLLM

    s = get_settings()
    assert s.llm_provider == "bedrock", "this test compares two Bedrock routes"
    key = s.aws_bearer_token_bedrock.get_secret_value()
    routes = {api: BedrockLLM(s.aws_region, s.llm_timeout_s, api_key=key, hedge_after_s=0.0, stream_api=api,
                              cache_mode=s.bedrock_cache_mode) for api in ("converse", "responses")}
    stats = {api: {"pass": 0, "ttft": [], "total": [], "cached": 0, "calls": 0, "used": set()} for api in routes}
    for rnd, order in enumerate((("converse", "responses"), ("responses", "converse")), 1):
        for case in CASES:
            for api in order:
                buf = io.StringIO()
                t0 = time.perf_counter()
                with contextlib.redirect_stdout(buf):
                    ok = await one(routes[api], s, case)
                total = round((time.perf_counter() - t0) * 1000)
                out = buf.getvalue()
                ttft = int(out.split("first token ", 1)[1].split(" ")[0]) if "first token " in out else None
                cached = out.split("cached ", 1)[1].split(",")[0] if "cached " in out else "0"
                st = stats[api]
                st["pass"] += ok
                st["calls"] += 1
                st["total"].append(total)
                if ttft:
                    st["ttft"].append(ttft)
                st["cached"] += int(cached) if cached.isdigit() else 0
                st["used"].add(routes[api].stream_api)
                print(f"round {rnd} {api:9} {'PASS' if ok else 'FAIL'} first token {ttft} ms, whole {total} ms, "
                      f"cached {cached} | {case[0]}")
                if not ok:
                    print("   " + out.strip().replace("\n", "\n   ")[:900])
    print("\nroute      pass   first token median / worst   whole reply median   cached tokens   route really used")
    for api, st in stats.items():
        print(f"{api:9}  {st['pass']}/{st['calls']}   {statistics.median(st['ttft']):>6.0f} / {max(st['ttft'])} ms"
              f"            {statistics.median(st['total']):>6.0f} ms          {st['cached']:>8}        {', '.join(st['used'])}")


if __name__ == "__main__":
    asyncio.run(main())
