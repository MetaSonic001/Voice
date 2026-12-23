"""Policy: what code allows, whatever the model proposed (D11, ADR 0041, 0044). The model never decides access.

Before the model (`answered_in_code`): injection attempts, and small talk code answers with no LLM call.

After the model's header:
- `reroute`: a request that is really another one is moved there: a department's safety net (fraud words the model
  filed as something else) or a capability that says so from its arguments (a block because the card is lost);
- `decide`: the department must be switched on, else the older engine takes the turn; a capability must be in
  that department's list (filed under the wrong one, it is re-filed and traced), be switched on and have readable
  arguments; own data and actions need a verified caller;
- AGENT_TOOLS=off: only the knowledge search and a transfer run; anything else is handed to a person.
"""

from dataclasses import dataclass

from app.agent import departments
from app.agent.capabilities import REGISTRY
from app.agent.protocol import Header
from app.services.guard import injection
from app.services.smalltalk import is_courtesy, is_fragment, is_plain_greeting, is_repeat

RESUME = "resume"  # task stack (agent/memory.py): go back to a parked request


@dataclass
class Decision:
    action: str  # answer | run | verify | v1 | refuse | handover (AGENT_TOOLS=off)
    reason: str = ""
    department: str = ""  # the department the turn is filed under (may differ from the header: re-filed)


def answered_in_code(question: str) -> str:
    """Why this sentence needs no model ("" = it does)."""
    if injection(question):
        return "injection"
    if is_courtesy(question) or is_plain_greeting(question) or is_fragment(question) or is_repeat(question):
        return "small talk"  # thanks, bye, hello, "hmm", "say that again"
    return ""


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


def reroute(header: Header, question: str, settings) -> str:
    """Move a request to the capability it really is (the header is changed). Returns that capability, "" = no change."""
    cap = REGISTRY.get(header.capability)
    to = cap.redirect(header.args) if cap is not None and cap.redirect else None
    if to is None and (found := departments.screened(question)) and header.capability != found[0]:
        to = found
    if to is None:
        return ""
    header.capability, header.args = to[0], dict(to[1])
    header.cannot = header.bad_args = False
    off = disabled(settings)
    header.department = next(iter(departments.owner_of(to[0])), "") if to[0] not in off else ""  # "" = the older engine
    return to[0]


def decide(header: Header, verified: bool, settings) -> Decision:
    dept, off = header.department, disabled(settings)
    if not dept or dept in off:
        return Decision("v1", f"department {dept or 'missing'}" + (" switched off" if dept in off else ""))
    name = header.capability
    if departments.get(dept) is None:  # a name that is no department: the capability's owner, else general
        dept = next((d for d in departments.owner_of(name) if d not in off), "general")
    if not name:
        return Decision("refuse", "no source", dept) if header.cannot else Decision("answer", "", dept)
    needs_tools = name != RESUME and (name not in REGISTRY or REGISTRY[name].needs_tools)
    if tools_off(settings) and needs_tools:  # before any access rule: nothing runs, not even the keypad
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
    if name == "verify":
        return Decision("answer", "already verified", dept) if verified else Decision("verify", reason, dept)
    if cap.access == "verified" and not verified:
        return Decision("verify", f"{name} needs a verified caller", dept)
    return Decision("run", reason, dept)
