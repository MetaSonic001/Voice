"""Policy: what code allows, whatever the model proposed (D11). The model never decides access.

Before the model (`stays_with_v1`): sentences that v1's own workflows must handle, decided in code with no LLM call:
fraud and risk words (fraud first), and instruction-injection attempts.

After the model's header (`decide`): the department must be one this engine handles, the capability must exist and be
switched on, its arguments must be readable, and own-data capabilities need a verified caller.
"""

from dataclasses import dataclass

from app.agent.protocol import Header
from app.capabilities.registry import REGISTRY
from app.services.guard import injection, risk_flags
from app.services.smalltalk import is_courtesy, is_fragment, is_repeat

DEPARTMENTS = ("products", "accounts", "general")


@dataclass
class Decision:
    action: str  # answer | run | verify | v1 | refuse
    reason: str = ""


def stays_with_v1(question: str) -> str:
    """Why this sentence goes straight to v1 ("" = it doesn't)."""
    if risk_flags(question):
        return "risk"
    if injection(question):
        return "injection"
    if is_courtesy(question) or is_fragment(question) or is_repeat(question):
        return "small talk"  # v1 answers these in code with no LLM call: thanks, bye, "hmm", "say that again"
    return ""


def disabled(settings) -> set[str]:
    return {c.strip() for c in str(getattr(settings, "agent_disabled", "") or "").split(",") if c.strip()}


def decide(header: Header, verified: bool, settings) -> Decision:
    if header.department not in DEPARTMENTS:
        return Decision("v1", f"department {header.other or header.department or 'missing'}")
    name = header.capability
    if not name:
        return Decision("refuse", "no source") if header.cannot else Decision("answer")
    cap = REGISTRY.get(name)
    if cap is None:
        return Decision("refuse", f"unknown capability {name}")
    if name in disabled(settings):
        return Decision("refuse", f"capability {name} switched off")
    if header.bad_args:
        return Decision("refuse", f"unreadable arguments for {name}")
    if name == "verify":
        return Decision("answer", "already verified") if verified else Decision("verify")
    if cap.access == "verified" and not verified:
        return Decision("verify", f"{name} needs a verified caller")
    return Decision("run")
