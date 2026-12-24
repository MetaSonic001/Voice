"""The journey copilot (ADR 0035): an AI reviewer first, a drafter second. It proposes; the product manager decides.

review(): finds holes in one journey (missing branches, untested paths, unclear wording, overlapping intents, open
  bank decisions, risks) and proposes ready-to-add tests. Mechanical problems are already found by code
  (flows.validate) and are passed in so the model doesn't repeat them.
draft(): turns a brief into a proposed journey built only from approved capabilities and fields. The proposal is
  validated by code and returned as a change set; nothing is saved until the product manager accepts it.

Both are one LLM call (the answer model, low effort). Prompts: content/prompts/copilot_review.md and copilot_draft.md
(locked). The model sees definitions and synthetic examples only, never a caller's data.
"""

import json
import re

from app.services.capabilities import catalogue as capability_catalogue
from app.services.content import PM_PREFIX, SEED, Catalog
from app.services.flowtests import DEMO_CALLERS
from app.services.flows import readable, uses, validate
from app.services.guardrails import GUARDRAILS

FINDING_KINDS = ("missing_branch", "missing_test", "unclear_wording", "overlapping_intent", "open_question", "risk")
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "findings": {"type": "array", "maxItems": 10, "items": {
            "type": "object",
            "properties": {"kind": {"type": "string", "enum": list(FINDING_KINDS)},
                           "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                           "step": {"type": "string"}, "text": {"type": "string"},
                           "suggestion_type": {"type": "string", "enum": ["test", "rule", "response", "question", "none"]},
                           "suggestion": {"type": "string"}},
            "required": ["kind", "severity", "step", "text", "suggestion_type", "suggestion"], "additionalProperties": False}},
    },
    "required": ["summary", "findings"], "additionalProperties": False,
}
DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"}, "description": {"type": "string"},
        "steps_json": {"type": "string"}, "start": {"type": "string"},
        "new_responses_json": {"type": "string"}, "tests_json": {"type": "string"},
        "questions": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
    },
    "required": ["name", "description", "steps_json", "start", "new_responses_json", "tests_json", "questions"],
    "additionalProperties": False,
}
_SLUG = re.compile(r"[^a-z0-9]+")


def _context(catalog: Catalog) -> dict:
    return {"capabilities": capability_catalogue(), "demo_callers": list(DEMO_CALLERS),
            "patterns": [{"name": p.get("name"), "what": p.get("what")} for p in (catalog.patterns or {}).values()],
            "guardrails": [{"name": n, "what": w} for n, w, _ in GUARDRAILS]}


async def review(llm, model: str, catalog: Catalog, journey: str) -> dict:
    flow = (catalog.flows or {}).get(journey)
    if not flow:
        raise ValueError("This journey has no flow to review yet.")
    used = uses(flow)
    payload = _context(catalog) | {
        "journey": {"id": journey, "name": flow.get("name"), "description": flow.get("description", ""),
                    "start": flow.get("start"), "steps": readable(flow), "raw_steps": flow.get("steps")},
        "sentences": {mid: {"name": catalog.messages[mid].get("name", mid), "en": catalog.text(mid).get("en")}
                      for mid in used["responses"] if mid in catalog.messages},
        "intents": [{"id": i["id"], "name": i.get("name"), "examples": (i.get("examples") or {}).get("en", [])}
                    for i in (catalog.intents or {}).values()],
        "saved_tests": [{"name": t.get("name"), "turns": t.get("turns")} for t in (catalog.tests or {}).values()
                        if t.get("journey") == journey],
        "found_by_code": [p["text"] for p in validate(flow, catalog)],
    }
    data, _ = await llm.json(model, SEED.prompts["copilot_review"], json.dumps(payload, ensure_ascii=False, default=str),
                             REVIEW_SCHEMA, effort="low")
    findings = []
    for f in (data.get("findings") or [])[:10]:
        item = {k: f.get(k, "") for k in ("kind", "severity", "step", "text", "suggestion_type", "suggestion")}
        if item["suggestion_type"] == "test":
            test = _json(item["suggestion"])
            if isinstance(test, dict) and test.get("turns"):
                test.update(journey=journey, id=_slug(f"ai_{test.get('name') or 'test'}"))
                item["test"] = test
            else:
                item["suggestion_type"] = "none"
        findings.append(item)
    return {"summary": str(data.get("summary") or ""), "findings": findings}


async def draft(llm, model: str, catalog: Catalog, brief: str, domain: str) -> dict:
    """A proposed journey from a brief, as a change set the editor can apply, plus what code found wrong with it."""
    payload = _context(catalog) | {
        "brief": brief[:2000],
        "request_and_caller_fields": capability_catalogue()["request"] + capability_catalogue()["caller"],
        "existing_sentences": [{"id": mid, "name": m.get("name", mid), "en": m["text"].get("en")}
                               for mid, m in list(catalog.messages.items())[:400] if isinstance(m["text"].get("en"), str)],
        "phrases": [{"id": pid, "name": p.get("name")} for pid, p in (catalog.phrases or {}).items()],
    }
    data, _ = await llm.json(model, SEED.prompts["copilot_draft"], json.dumps(payload, ensure_ascii=False, default=str),
                             DRAFT_SCHEMA, effort="low")
    jid = _slug(data.get("name") or "new_journey")
    while jid in (catalog.flows or {}):
        jid += "_2"
    steps = {}
    for s in _json(data.get("steps_json")) or []:
        if isinstance(s, dict) and s.get("id"):
            steps[_slug(s["id"])] = {**s, "id": _slug(s["id"])}
    responses, messages = {}, {}
    for r in _json(data.get("new_responses_json")) or []:
        if isinstance(r, dict) and r.get("en"):
            rid = PM_PREFIX + _slug(r.get("id") or r.get("name") or "line")
            responses[rid] = {"name": str(r.get("name") or rid)[:80]}
            messages[rid] = {"en": str(r["en"])[:600]}
            for s in steps.values():  # the model may refer to its new sentence by its short id
                if s.get("response") in (r.get("id"), _slug(r.get("id") or "")):
                    s["response"] = rid
    flow = {"id": jid, "name": str(data.get("name") or jid)[:80], "description": str(data.get("description") or "")[:600],
            "status": "enabled", "mode": "legacy", "hook": "", "entry": [], "start": _slug(data.get("start") or ""),
            "steps": steps, "order": list(steps)}
    tests = {}
    for t in _json(data.get("tests_json")) or []:
        if isinstance(t, dict) and t.get("turns"):
            tid = _slug(f"ai_{jid}_{t.get('name') or len(tests) + 1}")
            tests[tid] = {**t, "id": tid, "journey": jid}
    from dataclasses import replace

    trial = replace(catalog, flows={**(catalog.flows or {}), jid: flow},
                    messages={**catalog.messages, **{rid: {"text": messages[rid], "name": responses[rid]["name"], "created": True}
                                                     for rid in responses}})
    return {"journey": jid, "domain": domain, "questions": [str(q) for q in data.get("questions") or []],
            "changes": {"flows": {jid: flow}, "responses": responses, "messages": messages, "tests": tests},
            "problems": validate(flow, trial)}


def _json(text):
    try:
        return json.loads(text) if isinstance(text, str) and text.strip() else None
    except ValueError:
        return None


def _slug(text: str) -> str:
    return _SLUG.sub("_", str(text).lower()).strip("_")[:50] or "item"
