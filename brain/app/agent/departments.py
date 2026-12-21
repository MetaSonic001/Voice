"""The department registry (ADR 0041). The engine knows no department by name: it finds them here.

A department is a package `app/departments/<name>/` whose `__init__.py` defines `DEPARTMENT = Department(...)`, plus
its playbook `brain/content/departments/<name>/playbook.md` (read as the locked prompt `dept_<name>`). Adding one:
write both, list the package in `app/departments/__init__.py`, add its tests under `tests/unit/brain/departments/`.

Departments not listed here (fraud, complaints, payments, sales, transfers) are still v1's: the model names them with
`@dept other <name>` and v1 takes the turn before anything is said.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

V1_DEPARTMENTS = ("fraud", "complaints", "payments", "sales", "priority", "handover")  # still v1's (agent prompt: @dept other)


@dataclass(frozen=True)
class Department:
    name: str
    about: str  # one line the model reads in the department index
    capabilities: tuple[str, ...]  # the only capabilities a turn of this department may run
    team: str  # v1's team (catalog settings.departments) a colleague offer transfers to
    passage_note: Callable[[str, str], str] | None = field(default=None, compare=False)  # (question, passage) -> note
    # v1 pending-question kinds this department's flows leave open that must not be lost when the caller asks
    # something else first: they are parked on the task stack and asked again (cards: the confirmation, which card,
    # temporary or permanent)
    guarded: tuple[str, ...] = ()
    # (question, kept passages, every ranked search result) -> results to add: a passage the answer needs that ranked
    # below the cut (deposits: the part of a rate table holding the row for the tenure asked)
    more_passages: Callable[[str, list, list], list] | None = field(default=None, compare=False)


_ALL: dict[str, Department] = {}


def register(d: Department) -> Department:
    assert d.name not in _ALL and d.name not in V1_DEPARTMENTS and d.name != "other", d.name
    _ALL[d.name] = d
    return d


def all_departments() -> dict[str, Department]:
    """Every department, in the order the package lists them (importing it registers them)."""
    import app.departments  # noqa: F401  (registers on first import)
    return _ALL


def get(name: str) -> Department | None:
    return all_departments().get(name)


def owner_of(capability: str) -> list[str]:
    """The departments that list this capability."""
    return [d.name for d in all_departments().values() if capability in d.capabilities]


def guarding(kind: str) -> str:
    """The department whose open question this is, if it must be parked rather than dropped ("" = not guarded)."""
    return next((d.name for d in all_departments().values() if kind and kind in d.guarded), "")


def passage_notes(question: str, text: str) -> str:
    """Notes code adds under a passage (e.g. deposits: the rate row that covers the tenure asked). The department is
    not known yet when the first call is built, so every department's hook is asked; each answers only for its own."""
    notes = [d.passage_note(question, text) for d in all_departments().values() if d.passage_note]
    return "\n".join(n for n in notes if n)


def more_passages(question: str, kept: list, ranked: list) -> list:
    """Search results to add to the kept passages, from every department's hook (each answers only for its own)."""
    extra = [h for d in all_departments().values() if d.more_passages for h in d.more_passages(question, kept, ranked)]
    seen = {h.chunk_id for h in kept}
    return [h for h in extra if h.chunk_id not in seen and not seen.add(h.chunk_id)]


def index() -> str:
    """The department index the model reads (static, cached)."""
    return "\n".join(f"- {d.name}: {d.about}" for d in all_departments().values())
