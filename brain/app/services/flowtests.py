"""Saved journey tests, coverage and the code-vs-flow comparison (ADR 0035).

A saved test is a conversation with expected results, run against an exact catalogue (the draft under review, or a
release): what the caller asks (the request as understood, so no LLM is needed) and replies, then per turn the expected
outcome, sentences used, words said or not said, data disclosed, capabilities called, and any handover. Tests use the
synthetic bank customers and never change anything (actions are simulated). Critical tests that fail block publishing.

Like tau-bench, a test checks what happened (actions, disclosures, outcome) first; wording is checked by the sentences
used and a few words, not by an exact transcript, so a reworded response doesn't break every test.
"""

import logging
from dataclasses import asdict, fields as dc_fields

from app.services import content
from app.services.capabilities import RunContext
from app.services.content import Catalog
from app.services.flows import Engine, FlowError, readable
from app.services.personal import PersonalQuery
from app.services.runtime import compare
from app.services.personal import answer as legacy_answer

logger = logging.getLogger(__name__)
_PQ = {f.name for f in dc_fields(PersonalQuery)}


def _request(flow: dict, request: dict) -> dict:
    """The request as the live hook would see it (a bank-data question carries every PersonalQuery field)."""
    if flow.get("hook") == "personal":
        q = PersonalQuery(**{k: v for k, v in request.items() if k in _PQ})
        return asdict(q) | {k: v for k, v in request.items() if k not in _PQ}
    return dict(request)


def _caller(bank, mobile: str):
    """The full customer record for a test caller (`find_by_mobile` alone has no accounts or cards), or None."""
    found = bank.find_by_mobile(mobile) if mobile and bank else None
    return bank.customer(found.cif) if found else None


def run_test(test: dict, catalog: Catalog, bank, today) -> dict:
    journey = test.get("journey", "")
    flow = (catalog.flows or {}).get(journey)
    out = {"id": test.get("id"), "name": test.get("name", ""), "journey": journey, "critical": bool(test.get("critical")),
           "passed": False, "turns": [], "problems": []}
    if not flow:
        out["problems"].append(f"Journey '{journey}' has no flow.")
        return out
    customer = _caller(bank, test.get("caller", ""))
    lang = test.get("language", "en")
    engine, run = Engine(catalog), None
    content.use(catalog)
    try:
        for i, turn in enumerate(test.get("turns") or []):
            ctx = RunContext(lang, customer, _request(flow, turn.get("request") or {}), today, simulate=True,
                             caller={"verified": customer is not None, "language": lang})
            used = content.track()
            try:
                if i == 0:
                    result = engine.start(journey, ctx)
                elif run is None:
                    out["turns"].append({"problems": ["The journey had already finished: nothing waits for this reply."]})
                    break
                else:
                    result = engine.resume(run, turn.get("reply", ""), ctx)
                    if result is None:
                        out["turns"].append({"reply": turn.get("reply"), "problems": ["The reply wasn't taken as an answer "
                                                                                       "to the question (it left the journey)."]})
                        break
            except FlowError as e:
                out["turns"].append({"problems": [f"The flow stopped: {e}"]})
                break
            run = result.pending
            problems = check_turn(turn.get("expect") or {}, result, used)
            out["turns"].append({"request": turn.get("request"), "reply": turn.get("reply"), "said": result.sentences,
                                 "outcome": result.outcome, "trace": result.trace, "disclosed": result.fields,
                                 "capabilities": result.used, "handover": result.handover, "responses": list(used),
                                 "problems": problems})
    finally:
        content.use(None)
    out["passed"] = bool(out["turns"]) and len(out["turns"]) == len(test.get("turns") or []) and \
        not any(t.get("problems") for t in out["turns"]) and not out["problems"]
    return out


def simulate(catalog: Catalog, bank, today, journey: str, caller: str, lang: str, request: dict | None = None,
             reply: str = "", run: dict | None = None) -> dict:
    """One turn of a test conversation on the editor's Test view: start with a request, or answer the waiting question
    (`run`, as returned last time). Synthetic customer, actions simulated, nothing saved."""
    flow = (catalog.flows or {}).get(journey)
    if not flow:
        return {"error": "This journey has no flow yet."}
    customer = _caller(bank, caller)
    req = _request(flow, request or ((run or {}).get("scope") or {}).get("request") or {})
    ctx = RunContext(lang, customer, req, today, simulate=True, caller={"verified": customer is not None, "language": lang})
    content.use(catalog)
    used = content.track()
    try:
        result = Engine(catalog).start(journey, ctx) if run is None else Engine(catalog).resume(run, reply, ctx)
    except FlowError as e:
        return {"error": f"The flow stopped: {e}"}
    finally:
        content.use(None)
    if result is None:
        return {"error": "That reply isn't an answer to the question: in a call, the conversation would handle it as a new "
                         "request and the journey would end."}
    return {"said": result.sentences, "outcome": result.outcome, "trace": result.trace, "run": result.pending,
            "handover": result.handover, "disclosed": result.fields, "capabilities": result.used, "responses": list(used),
            "handed_back": result.legacy, "request": req,
            "expect": {"outcome": result.outcome, "responses": list(used), "capabilities": result.used,
                       **({"handover": result.handover["department"]} if result.handover else {})}}


def check_turn(expect: dict, result, used: list) -> list[str]:
    problems = []
    said = " ".join(result.sentences)
    if expect.get("outcome") and result.outcome != expect["outcome"]:
        problems.append(f"Outcome was {result.outcome}, expected {expect['outcome']}.")
    for mid in expect.get("responses") or []:
        if mid not in used:
            problems.append(f"Didn't say the response {mid}.")
    for words in expect.get("says") or []:
        if words.lower() not in said.lower():
            problems.append(f"Didn't say \"{words}\".")
    for words in expect.get("not_says") or []:
        if words.lower() in said.lower():
            problems.append(f"Said \"{words}\", which it shouldn't.")
    for key in expect.get("disclosed") or []:
        if key not in result.fields:
            problems.append(f"Didn't record disclosing {key}.")
    if "disclosed_only" in expect and sorted(result.fields) != sorted(expect["disclosed_only"]):
        problems.append(f"Disclosed {result.fields}, expected exactly {expect['disclosed_only']}.")
    for cap in expect.get("capabilities") or []:
        if cap not in result.used:
            problems.append(f"Didn't use {cap}.")
    for cap in expect.get("not_capabilities") or []:
        if cap in result.used:
            problems.append(f"Used {cap}, which it shouldn't.")
    if expect.get("handover") and (result.handover or {}).get("department") != expect["handover"]:
        problems.append(f"Expected a handover to {expect['handover']}.")
    for step in expect.get("path") or []:
        if step not in [t.get("step") for t in result.trace]:
            problems.append(f"Didn't go through the step {step}.")
    return problems


def run_all(catalog: Catalog, bank, today, journey: str | None = None) -> dict:
    tests = [t for t in (catalog.tests or {}).values() if not journey or t.get("journey") == journey]
    results = []
    for t in tests:
        try:
            results.append(run_test(t, catalog, bank, today))
        except Exception as e:  # a broken test must not break the page
            logger.exception("journey test crashed")
            results.append({"id": t.get("id"), "name": t.get("name", ""), "journey": t.get("journey"),
                            "critical": bool(t.get("critical")), "passed": False, "turns": [],
                            "problems": [f"The test crashed: {type(e).__name__}: {e}"]})
    failed = [r for r in results if not r["passed"]]
    return {"release": catalog.release, "total": len(results), "passed": len(results) - len(failed),
            "failed": len(failed), "critical_failed": [r["id"] for r in failed if r["critical"]],
            "results": results, "coverage": coverage(catalog, results)}


def coverage(catalog: Catalog, results: list) -> dict:
    """Per journey: which steps, branch rules and responses the tests exercised, and which they never reach."""
    out = {}
    for jid, flow in (catalog.flows or {}).items():
        steps = flow.get("steps") or {}
        rules = {f"{sid}:{r.get('label') or f'rule {i + 1}'}" for sid, s in steps.items() if s.get("type") == "branch"
                 for i, r in enumerate(s.get("rules") or [])} | \
                {f"{sid}:otherwise" for sid, s in steps.items() if s.get("type") == "branch"}
        responses = {s["response"] for s in steps.values() if s.get("response")}
        seen_steps, seen_rules, seen_responses = set(), set(), set()
        tests = [r for r in results if r.get("journey") == jid]
        for r in tests:
            for t in r.get("turns") or []:
                seen_responses |= set(t.get("responses") or []) & responses
                for e in t.get("trace") or []:
                    seen_steps.add(e.get("step"))
                    if e.get("type") == "branch":
                        seen_rules.add(f"{e['step']}:{e.get('rule')}")
        out[jid] = {"tests": len(tests), "steps": [len(seen_steps & set(steps)), len(steps)],
                    "rules": [len(seen_rules & rules), len(rules)], "responses": [len(seen_responses), len(responses)],
                    "untested_steps": sorted(set(steps) - seen_steps), "untested_rules": sorted(rules - seen_rules),
                    "untested_responses": sorted(responses - seen_responses)}
    return out


# ───────── the code-vs-flow comparison (migration proof, the offline twin of shadow mode) ─────────

DEMO_CALLERS = tuple(f"90000001{i:02d}" for i in range(1, 8))
VARIANTS = (  # requests a balance-style journey must answer exactly like the code does
    {"topic": "balance"}, {"topic": "balance", "account": "salary"}, {"topic": "balance", "account": "both"},
    {"topic": "balance", "account": "4521"}, {"topic": "balance", "account": "digital"}, {"topic": "balance", "account": "9999"},
    {"topic": "balance", "detail": "available_only"}, {"topic": "balance", "detail": "available_only", "account": "salary"},
    {"topic": "transactions", "detail": "hold_why"}, {"topic": "transactions", "detail": "hold_why", "amount": 2500},
    {"topic": "transactions", "detail": "hold_why", "amount": 999},
)


def parity(catalog: Catalog, bank, today, journey: str, languages=("en", "hi", "hinglish")) -> dict:
    """Run a personal-hook flow and the code on every demo caller x request x language; list every difference."""
    from app.services.runtime import entry_flow

    flow = (catalog.flows or {}).get(journey)
    if not flow or flow.get("hook") != "personal":
        return {"journey": journey, "checked": 0, "same": 0, "differences": [],
                "note": "Only journeys that answer bank-data questions can be compared with the code."}
    checked, same, diffs, handed_back = 0, 0, [], 0
    content.use(catalog)
    try:
        for mobile in DEMO_CALLERS:
            customer = _caller(bank, mobile)
            if customer is None:
                continue
            for variant in VARIANTS:
                request = _request(flow, variant)
                hit = entry_flow(_force(catalog), "personal", request)
                if not hit or hit["id"] != journey:
                    continue
                for lang in languages:
                    q = PersonalQuery(**{k: v for k, v in variant.items() if k in _PQ})
                    code = legacy_answer(customer, q, lang, today)
                    ctx = RunContext(lang, customer, request, today, simulate=True, caller={"verified": True, "language": lang})
                    checked += 1
                    try:
                        result = Engine(catalog).start(journey, ctx)
                    except FlowError as e:
                        diffs.append({"caller": mobile, "request": variant, "language": lang, "error": str(e)})
                        continue
                    if result.legacy:
                        handed_back += 1
                        same += 1
                        continue
                    c = compare(code, result)
                    if c["same"]:
                        same += 1
                    else:
                        diffs.append({"caller": mobile, "request": variant, "language": lang} | c)
    finally:
        content.use(None)
    return {"journey": journey, "checked": checked, "same": same, "handed_back": handed_back, "differences": diffs[:50]}


def _force(catalog: Catalog) -> Catalog:
    """The catalogue with hooked flows treated as running (to find which flow a request would reach)."""
    from dataclasses import replace

    return replace(catalog, preview=True)


def overview(catalog: Catalog) -> list:
    return [{"id": jid, "rules": readable(f)} for jid, f in (catalog.flows or {}).items()]
