"""Where the product manager's own journeys plug into a live call (ADR 0006, 0011).

An intent of kind "custom", enabled and attached to a journey that is live (hook "custom"), is listed to the agent with
its examples. The agent names it (`@do journey {"intent": ...}`, app/departments/common.py) and code runs the journey.
With none published, the agent's instructions are exactly as before. In a preview (a test call on the draft from the
console) every attached journey runs as if live, and actions are simulated.
"""

from app.services.content import Catalog
from app.services.flows import needs_verification


def custom_intents(catalog: Catalog) -> dict:
    """The custom intents a caller can reach now: intent id -> the intent."""
    out = {}
    for iid, intent in (catalog.intents or {}).items():
        if intent.get("recognition") != "custom" or intent.get("status", "enabled") != "enabled":
            continue
        flow = (catalog.flows or {}).get(intent.get("journey", ""))
        if (flow and flow.get("hook") == "custom" and flow.get("status") not in ("disabled", "archived")
                and (catalog.preview or flow.get("mode") == "live")):
            out[iid] = intent
    return out


def journey_of(catalog: Catalog, intent_id: str) -> tuple[str, bool] | None:
    """(journey id, needs a verified caller) for a custom intent that is live; None when it isn't."""
    intent = custom_intents(catalog).get(intent_id)
    if intent is None:
        return None
    return intent["journey"], needs_verification(catalog.flows[intent["journey"]])


def for_prompt(catalog: Catalog) -> str:
    """The bank's own requests as the model reads them ("" when none is live)."""
    lines = []
    for iid, it in custom_intents(catalog).items():
        examples = [e for lang in ("en", "hi", "hinglish") for e in (it.get("examples") or {}).get(lang, [])][:6]
        lines.append(f"- {iid}: {it.get('name', iid)}. {it.get('description', '')} Examples: " + "; ".join(f'"{e}"' for e in examples))
    if not lines:
        return ""
    return ('THE BANK\'S OWN REQUESTS. When the caller asks for one of these, write @do journey {"intent": "<id>"} and '
            "nothing after your short bridge line.\n" + "\n".join(lines))
