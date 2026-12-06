"""Where authored journeys plug into a live call (ADR 0035). Engineering owns these hooks; a flow picks one.

hook "personal": questions about the caller's own accounts, after verification. The first flow (in catalogue order)
  with this hook whose `entry` matches the request takes it:
    mode legacy  the code-managed journey answers; the flow is not run
    mode shadow  the code answers; the flow runs alongside (read-only) and the difference is recorded on the turn
    mode live    the flow answers; a case it hands back (`legacy` step) or an error goes to the code, never to silence

hook "custom": the product manager's own intents. The understanding call learns them only when at least one is enabled
  on a flow in shadow or live mode, so with none published the prompt and schema are exactly as before (no change for
  callers, and the replay cache still matches):
    mode shadow  recognised and recorded on the turn, but the call goes on as before (measure routing first)
    mode live    the caller goes into that journey

In a preview (a test call on the draft from the console) every hooked flow runs as if live, and actions are simulated.
"""

import copy
import logging
from dataclasses import asdict

from app.services import content
from app.services.capabilities import RunContext
from app.services.content import Catalog
from app.services.flows import Engine, FlowError, check
from app.services.personal import PersonalAnswer, PersonalQuery
from app.services.personal import answer as legacy_answer

logger = logging.getLogger(__name__)


def _runs(flow: dict, catalog: Catalog) -> bool:
    if flow.get("status") in ("disabled", "archived"):
        return False
    return catalog.preview or flow.get("mode") in ("shadow", "live")


def _live(flow: dict, catalog: Catalog) -> bool:
    return catalog.preview or flow.get("mode") == "live"


def entry_flow(catalog: Catalog, hook: str, request: dict) -> dict | None:
    scope = {"request": request}
    for flow in (catalog.flows or {}).values():
        if flow.get("hook") != hook or not _runs(flow, catalog):
            continue
        for entry in flow.get("entry") or []:
            if all(check(c, scope) for c in entry.get("when") or []):
                return flow
    return None


def personal_answer(customer, q: PersonalQuery, lang: str, today, question: str = "") -> tuple[PersonalAnswer, dict | None]:
    """The answer to a question about the caller's own accounts, from an authored flow when one is live for it."""
    catalog = content.current()
    request = asdict(q) | {"question": question}
    flow = entry_flow(catalog, "personal", request)
    if flow is None:
        return legacy_answer(customer, q, lang, today), None
    ctx = RunContext(lang, customer, request, today, simulate=catalog.preview, caller={"verified": True, "language": lang})
    live = _live(flow, catalog)
    try:
        with content.untracked() if not live else _nothing():
            result = Engine(catalog).start(flow["id"], ctx)
        error = ""
    except FlowError as e:
        result, error = None, str(e)
        logger.warning("journey flow failed", extra={"data": {"journey": flow["id"], "error": error}})
    info = {"journey": flow["id"], "mode": "preview" if catalog.preview else flow.get("mode"), "trace": result.trace if result else [],
            "error": error}
    if live:
        if result and not result.legacy and not result.pending and result.sentences:
            info["engine"] = "flow"
            outcome = result.outcome if result.outcome in ("answered", "clarify") else "answered"
            return PersonalAnswer(result.sentences, outcome, fields=result.fields), info
        info["engine"] = "code"
        info["reason"] = error or ("handed back to the code" if result and result.legacy else "the flow said nothing")
        return legacy_answer(customer, q, lang, today), info
    ans = legacy_answer(customer, q, lang, today)  # shadow: the code answers, the flow is compared
    info["engine"] = "code"
    if result and not result.legacy:
        info["shadow"] = compare(ans, result)
    elif result:
        info["shadow"] = {"same": True, "handed_back": True}
    return ans, info


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def compare(code: PersonalAnswer, flow) -> dict:
    """What the flow would have said vs what the code said (shadow mode, and the migration check)."""
    same_words = [s.strip() for s in code.sentences] == [s.strip() for s in flow.sentences]
    same_outcome = code.outcome == (flow.outcome if flow.outcome in ("answered", "clarify") else "answered")
    same_fields = sorted(code.fields) == sorted(flow.fields)
    out = {"same": same_words and same_outcome and same_fields, "words": same_words, "outcome": same_outcome,
           "disclosed": same_fields}
    if not out["same"]:
        out["code"] = {"sentences": code.sentences, "outcome": code.outcome, "fields": code.fields}
        out["flow"] = {"sentences": flow.sentences, "outcome": flow.outcome, "fields": flow.fields}
    return out


def match_intent(u, meta: dict, catalog: Catalog) -> str:
    """Which catalogue intent the understanding of a turn corresponds to ("" when none): for the routing check.
    A custom intent the model picked wins; then the catalogue's intents by their `match` (risks first, then the most specific)."""
    custom = (meta or {}).get("custom_intent") or {}
    if custom.get("custom_intent"):
        return custom["custom_intent"]
    r = u.requests[0] if u.requests else None
    best, score = "", -1
    for iid, intent in (catalog.intents or {}).items():
        m = intent.get("match") or {}
        if intent.get("recognition") != "code" or not m:
            continue
        if "risk" in m:
            if m["risk"] in (u.risk or []):
                return iid
            continue
        if r is None or m.get("kind") != r.kind:
            continue
        points = 1
        if "topic" in m:
            if (r.personal or {}).get("topic") != m["topic"]:
                continue
            points += 1
        if "detail" in m:
            if (r.personal or {}).get("detail") not in m["detail"]:
                continue
            points += 1
        if "action" in m:
            if (r.action or {}).get("type") != m["action"]:
                continue
            points += 1
        if points > score:
            best, score = iid, points
    return best


# ───────── the product manager's own intents ─────────

def custom_intents(catalog: Catalog) -> dict:
    """Enabled intents of kind "custom" attached to a flow with the custom hook that runs (shadow or live)."""
    out = {}
    for iid, intent in (catalog.intents or {}).items():
        if intent.get("recognition") != "custom" or intent.get("status", "enabled") != "enabled":
            continue
        flow = (catalog.flows or {}).get(intent.get("journey", ""))
        if flow and flow.get("hook") == "custom" and _runs(flow, catalog):
            out[iid] = intent
    return out


def understanding_setup(catalog: Catalog, system: str, schema: dict, lenient: dict) -> tuple[str, dict, dict]:
    """The understanding prompt and schemas for this catalogue: unchanged unless custom intents are published."""
    intents = custom_intents(catalog)
    if not intents:
        return system, schema, lenient
    lines = []
    for iid, it in intents.items():
        examples = [e for lang in ("en", "hi", "hinglish") for e in (it.get("examples") or {}).get(lang, [])][:6]
        said = "; ".join(f'"{e}"' for e in examples)
        lines.append(f"- {iid}: {it.get('name', iid)}. {it.get('description', '')} Examples: {said}")
    system = (system + "\n\ncustom_intent: the bank's own requests below. If the turn asks for one of them, give its id; "
              "otherwise \"none\". Fill requests as usual either way.\n" + "\n".join(lines))
    enum = sorted(intents) + ["none"]

    def add(s: dict, strict: bool) -> dict:
        s = copy.deepcopy(s)
        s["properties"]["custom_intent"] = {"type": "string", "enum": enum} if strict else {"type": "string"}
        s["required"] = list(s.get("required", [])) + ["custom_intent"]
        return s

    return system, add(schema, True), add(lenient, False)


def apply_custom_intent(u, data: dict, catalog: Catalog) -> dict | None:
    """Route the turn into a PM journey when the model picked a live custom intent. Shadow: only recorded."""
    picked = str((data or {}).get("custom_intent") or "none")
    intents = custom_intents(catalog)
    if picked == "none" or picked not in intents:
        return None
    intent = intents[picked]
    flow = catalog.flows[intent["journey"]]
    info = {"custom_intent": picked, "journey": flow["id"], "mode": "preview" if catalog.preview else flow.get("mode")}
    if not _live(flow, catalog) or not u.requests:
        return info | {"routed": False}
    from app.domain import Request  # here: domain imports nothing from services

    first = u.requests[0]
    u.requests[0] = Request("custom", first.question, personal={"intent": picked, "journey": flow["id"]}, label=first.label,
                            ref=first.ref)
    u.intent, u.personal = "custom", u.requests[0].personal
    return info | {"routed": True}
