"""Policy: what code allows, whatever the model proposed (D11, ADR 0041). The model never decides access.

Before the model (`stays_with_v1`): sentences that v1's own workflows must handle, decided in code with no LLM call:
fraud and risk words (fraud first), instruction-injection attempts, and small talk v1 answers in code.

After the model's header (`decide`):
- the department must be one of Vaani's (app/departments/) and not switched off, else v1 takes the turn;
- a capability must be in that department's list. Filed under the wrong department but owned by another enabled one,
  the turn is re-filed there (traced); access rules are per capability either way;
- the capability must exist, be switched on and have readable arguments;
- a capability may hand the request to v1 from its arguments (cards: a block because the card is lost or stolen
  goes to v1's fraud journey, the same place the fraud words in `stays_with_v1` send it);
- own data and actions need a verified caller;
- AGENT_TOOLS=off: only the knowledge search runs; any other capability (and the keypad check) is handed to a person.
"""

from dataclasses import dataclass

from app.agent import departments
from app.agent.capabilities import REGISTRY

RESUME = "resume"  # task stack (agent/memory.py): go back to a parked request
from app.agent.protocol import Header
from app.services.guard import injection, risk_flags
from app.services.smalltalk import is_courtesy, is_fragment, is_plain_greeting, is_repeat


@dataclass
class Decision:
    action: str  # answer | run | verify | v1 | refuse | handover (AGENT_TOOLS=off)
    reason: str = ""
    department: str = ""  # the department the turn is filed under (may differ from the header: re-filed)


def stays_with_v1(question: str) -> str:
    """Why this sentence goes straight to v1 ("" = it doesn't)."""
    if risk_flags(question):
        return "risk"
    if injection(question):
        return "injection"
    if is_courtesy(question) or is_plain_greeting(question) or is_fragment(question) or is_repeat(question):
        return "small talk"  # v1 answers these in code with no LLM call: thanks, bye, hello, "hmm", "say that again"
    return ""


KB_ONLY = {"kb_search", RESUME}  # what still runs with AGENT_TOOLS=off (resume only re-asks code's own question)


def tools_off(settings) -> bool:
    """AGENT_TOOLS=off: the agent answers from the knowledge base only (see config.py)."""
    return str(getattr(settings, "agent_tools", "on") or "on").strip().lower() == "off"


def disabled(settings) -> set[str]:
    """AGENT_DISABLED: capability or department names, comma-separated. A department name sends that whole department
    back to v1; a capability name refuses just that capability. They can only restrict."""
    return {c.strip() for c in str(getattr(settings, "agent_disabled", "") or "").split(",") if c.strip()}


def enabled(settings) -> list[str]:
    off = disabled(settings)
    return [name for name in departments.all_departments() if name not in off]


def decide(header: Header, verified: bool, settings) -> Decision:
    dept, off = header.department, disabled(settings)
    if departments.get(dept) is None or dept in off:
        return Decision("v1", f"department {header.other or dept or 'missing'}" + (" switched off" if dept in off else ""))
    name = header.capability
    if not name:
        return Decision("refuse", "no source", dept) if header.cannot else Decision("answer", "", dept)
    if tools_off(settings) and name not in KB_ONLY:  # before any access rule: nothing runs, not even the keypad
        owners = [d for d in departments.owner_of(name) if d not in off] if name in REGISTRY else []
        team_of = dept if (dept in owners or not owners) else owners[0]  # the colleague offered is that team's
        return Decision("handover", f"tools switched off: {name}", team_of)
    if name == RESUME:  # the engine's own step, not a department's: code asks a parked request's question again
        return Decision("resume", "caller went back to a parked request", dept)
    cap = REGISTRY.get(name)
    if cap is None:
        return Decision("refuse", f"unknown capability {name}", dept)
    reason = ""
    if name not in departments.get(dept).capabilities:
        owners = [d for d in departments.owner_of(name) if d not in off]
        if not owners:
            return Decision("v1", f"capability {name}: its department is switched off")
        dept, reason = owners[0], f"refiled from {header.department}"
    if name in off:
        return Decision("refuse", f"capability {name} switched off", dept)
    if header.bad_args:
        return Decision("refuse", f"unreadable arguments for {name}", dept)
    if cap.hands_over and (why := cap.hands_over(header.args)):  # e.g. a block because the card is lost: fraud first
        return Decision("v1", why)
    if name == "verify":
        return Decision("answer", "already verified", dept) if verified else Decision("verify", reason, dept)
    if cap.access == "verified" and not verified:
        return Decision("verify", f"{name} needs a verified caller", dept)
    return Decision("run", reason, dept)
