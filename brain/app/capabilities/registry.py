"""The capability registry: every operation the Vaani agent may ask code to run (D11).

The model can only name a capability listed here, with arguments; code checks the access rule (agent/policy.py)
and runs it. A capability returns a `Result`: trusted values as slots (said by code, never seen by the model),
yes/no facts and counts the model may read, and passages for a knowledge answer. Unknown outcomes are explicit
(D12): `unavailable` is never turned into "not found" or "done".

Adding one: write its `run` in a module of this package (one per department), register it at the bottom of that
module, list the module in `capabilities/__init__.py`, and add its tests.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.agent.slots import Slots
from app.domain import Customer, Hit

ACCESS = ("public", "verified")
OUTCOMES = ("ok", "not_found", "unavailable")


@dataclass
class Context:
    """What a capability may use. Built per turn by the agent."""

    question: str  # the caller's masked words
    settings: object
    retriever: object = None
    customer: Customer | None = None  # only when verified
    timings: dict = field(default_factory=dict)
    early_search: object = None  # agent/search.EarlySearch, when one is running


@dataclass
class Result:
    status: str = "ok"  # one of OUTCOMES
    slots: Slots = field(default_factory=Slots)
    facts: list[str] = field(default_factory=list)  # lines the model may read (no values)
    passages: list[Hit] = field(default_factory=list)
    note: dict = field(default_factory=dict)  # for the trace


@dataclass(frozen=True)
class Capability:
    name: str
    department: str
    access: str  # one of ACCESS
    what: str  # one line the model reads
    args: str  # the arguments, as the model reads them
    run: Callable[[Context, dict], Awaitable[Result]]


REGISTRY: dict[str, Capability] = {}


def register(cap: Capability) -> Capability:
    assert cap.access in ACCESS and cap.name not in REGISTRY, cap.name
    REGISTRY[cap.name] = cap
    return cap


def for_prompt() -> str:
    """The capability list as the model reads it (static: it is part of the cached prefix)."""
    return "\n".join(f"- {c.name} ({c.access}): {c.what} Arguments: {c.args}" for c in REGISTRY.values())
