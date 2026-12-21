"""The capability registry: every operation the Vaani agent may ask code to run (D11, ADR 0041).

The model can only name a capability listed here, with arguments; code checks the department's scope and the access
rule (agent/policy.py) and runs it. Capabilities are written in the department packages (`app/departments/`) and
registered there; this module only holds the registry and its types, so the engine knows no bank operation.

A capability returns a `Result`:
- a read gives trusted values as slots (said by code, never seen by the model), yes/no facts and counts the model may
  read, and passages for a knowledge answer; a second, smaller LLM call phrases it;
- an action gives the sentences code says itself (`say`, the locked lines) and the question it leaves open
  (`pending`, read in code next turn): no second LLM call, and the model never says an action was done.
Unknown outcomes are explicit (D12): `unavailable` is never turned into "not found" or "done".
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.agent.slots import Slots
from app.domain import Customer, Hit

ACCESS = ("public", "verified")
KINDS = ("read", "action")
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
    session_id: str | None = None
    lang: str = "en"
    journeys: object = None  # services/journeys.Journeys: v1's tested executors (card actions, transfers)


@dataclass
class Result:
    status: str = "ok"  # one of OUTCOMES
    slots: Slots = field(default_factory=Slots)
    facts: list[str] = field(default_factory=list)  # lines the model may read (no values)
    passages: list[Hit] = field(default_factory=list)
    note: dict = field(default_factory=dict)  # for the trace
    say: list[str] = field(default_factory=list)  # an action: what code says (locked lines), no second LLM call
    pending: dict | None = None  # an action: the question it leaves open ("Shall I block ...?"), read in code next turn
    outcome: str = ""  # an action: confirm | clarify | answered


@dataclass(frozen=True)
class Capability:
    name: str
    access: str  # one of ACCESS
    what: str  # one line the model reads
    args: str  # the arguments, as the model reads them
    run: Callable[[Context, dict], Awaitable[Result]]
    kind: str = "read"  # one of KINDS. An action's bridge words are not said: code's confirmation line is
    # args -> why this request belongs to v1 ("" = it doesn't). Checked by policy before anything is said, so a
    # request the model filled in this department can still converge on v1's journey (cards: a lost card is fraud)
    hands_over: Callable[[dict], str] | None = None


REGISTRY: dict[str, Capability] = {}


def register(cap: Capability) -> Capability:
    assert cap.access in ACCESS and cap.kind in KINDS and cap.name not in REGISTRY, cap.name
    REGISTRY[cap.name] = cap
    return cap


def for_prompt(names) -> str:
    """The capability list as the model reads it (static: part of the cached prefix)."""
    return "\n".join(f"- {c.name} ({c.access}{', action' if c.kind == 'action' else ''}): {c.what} Arguments: {c.args}"
                     for c in (REGISTRY[n] for n in names))
