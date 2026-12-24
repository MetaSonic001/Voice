"""The capability registry: every operation the Vaani agent may ask code to run (D11, ADR 0041).

The model can only name a capability listed here, with arguments; code checks the department's scope and the access
rule (agent/policy.py) and runs it. Capabilities are written in the department packages (`app/departments/`) and
registered there; this module only holds the registry and its types, so the engine knows no bank operation.

A capability returns a `Result`:
- a read gives trusted values as slots (said by code, never seen by the model), yes/no facts and counts the model may
  read, and passages for a knowledge answer; a second, smaller LLM call phrases it;
- an action gives a `step` of the bank's journeys (services/journeys.py): the sentences code says itself and the
  question it leaves open. No second LLM call, and the model never says that something was done.
Unknown outcomes are explicit (D12): `unavailable` is never turned into "not found" or "done".
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.agent.slots import Slots
from app.domain import Customer, Hit
from app.services.journeys import Step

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
    journeys: object = None  # services/journeys.Journeys: the bank steps (cards, fraud, complaints, transfers)
    state: object = None  # services/state.CallState: what was already said or done in this call
    channel: str = "call"  # call | chat, for a transfer


@dataclass
class Result:
    status: str = "ok"  # one of OUTCOMES
    slots: Slots = field(default_factory=Slots)
    facts: list[str] = field(default_factory=list)  # lines the model may read (no values)
    passages: list[Hit] = field(default_factory=list)
    note: dict = field(default_factory=dict)  # for the trace
    step: Step | None = None  # code says these lines itself; `status` stays "ok"


@dataclass(frozen=True)
class Capability:
    name: str
    access: str  # one of ACCESS
    what: str  # one line the model reads ("" = not listed)
    args: str  # the arguments, as the model reads them
    run: Callable[[Context, dict], Awaitable[Result]]
    kind: str = "read"  # one of KINDS. An action's bridge words are not said: code's own line is
    intent: str = ""  # how the turn is labelled on the record ("" = by department and access)
    needs_tools: bool = True  # False: still runs with AGENT_TOOLS=off (a person is always reachable)
    # args -> (capability, args) when this request is really another one (a block because the card is lost is fraud)
    redirect: Callable[[dict], tuple[str, dict] | None] | None = None
    # (args, lang, state) -> words before and after "I'll send you a code": the caller hears that their report counts
    intro: Callable[[dict, str, object], tuple[str, str]] | None = None
    # (journeys, lang) -> what is said when the bank's systems can't be read ("" = the usual "please try again")
    bank_down: Callable[[object, str], Step] | None = None


REGISTRY: dict[str, Capability] = {}


def register(cap: Capability) -> Capability:
    assert cap.access in ACCESS and cap.kind in KINDS and cap.name not in REGISTRY, cap.name
    REGISTRY[cap.name] = cap
    return cap


def for_prompt(names) -> str:
    """The capability list as the model reads it (static: part of the cached prefix)."""
    return "\n".join(f"- {c.name} ({c.access}{', action' if c.kind == 'action' else ''}): {c.what} Arguments: {c.args}"
                     for c in (REGISTRY[n] for n in names) if c.what)
