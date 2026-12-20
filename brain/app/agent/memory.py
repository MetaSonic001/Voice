"""What the Vaani agent remembers across the turns of one call. Code owns it (D10): the model reads a short text view
and proposes; code decides what is written here.

Saved inside the call's existing state record (`CallState.agent`, a JSON column that already exists): no migration.

- `department`: the scope of the last turn (its rules are loaded into the next call).
- `ledger`: one short line per turn (topic and outcome), so turn 12 can refer back to turn 1 without the whole history.
- `tasks`: requests that are not finished (waiting for the keypad code, failed, unknown). A finished task leaves.
"""

from dataclasses import asdict, dataclass, field

MAX_LEDGER = 40  # about 15 tokens a line; older lines are dropped first
STATUSES = ("open", "waiting_code", "done", "failed", "unknown")


@dataclass
class Task:
    capability: str
    args: dict = field(default_factory=dict)
    status: str = "open"  # one of STATUSES
    turn: int = 0  # the turn that asked for it


@dataclass
class AgentMemory:
    department: str = "general"
    language: str = ""
    turn: int = 0
    ledger: list[str] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict | None) -> "AgentMemory":
        d = d or {}
        tasks = [Task(**{k: t[k] for k in Task.__dataclass_fields__ if k in t}) for t in d.get("tasks", [])]
        known = {k: d[k] for k in ("department", "language", "turn", "ledger") if k in d}
        return cls(**known, tasks=tasks)

    def to_dict(self) -> dict:
        return asdict(self)

    def note(self, department: str, gist: str, outcome: str) -> None:
        """One ledger line for this turn. `gist` is the caller's masked words, shortened: never a figure we said."""
        words = gist.split()
        short = " ".join(words[:10]) + (" ..." if len(words) > 10 else "")
        self.ledger.append(f"T{self.turn} {department}: {short} -> {outcome}")
        del self.ledger[:-MAX_LEDGER]

    def open_tasks(self) -> list[Task]:
        return [t for t in self.tasks if t.status not in ("done",)]

    def settle(self, capability: str, status: str) -> None:
        """The latest task for this capability reached `status`; a done task is removed."""
        for t in reversed(self.tasks):
            if t.capability == capability and t.status != "done":
                t.status = status
                break
        self.tasks = [t for t in self.tasks if t.status != "done"]

    def view(self) -> str:
        """What the model reads about the call so far (no values, no ids of the customer)."""
        lines = [f"Department so far: {self.department}. Turn {self.turn}."]
        if self.ledger:
            lines.append("Earlier turns:\n" + "\n".join(self.ledger[-12:]))
        waiting = self.open_tasks()
        if waiting:
            lines.append("Not finished: " + "; ".join(f"{t.capability} ({t.status})" for t in waiting[-3:]))
        return "\n".join(lines)
