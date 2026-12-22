"""What the Vaani agent remembers across the turns of one call. Code owns it (D10): the model reads a short text view
and proposes; code decides what is written here.

Saved inside the call's existing state record (`CallState.agent`, a JSON column that already exists): no migration.

- `department`: the scope of the last turn (its rules are loaded into the next call).
- `ledger`: one short line per turn (topic and outcome), so turn 12 can refer back to turn 1 without the whole history.
- `tasks`: requests that are not finished (waiting for the keypad code, failed, unknown). A finished task leaves.
  It is also the task stack (ADR 0041): a guarded question the caller left for a side question ("shall I block your
  card?" -> "what's the FD rate?") is parked here with its open question, and asked again once the side question is
  answered (last parked, first asked). Code decides when; the model only sees that it is waiting.
"""

from dataclasses import asdict, dataclass, field

MAX_LEDGER = 40  # about 15 tokens a line; older lines are dropped first
STATUSES = ("open", "waiting_code", "parked", "done", "failed", "unknown")
MAX_PARKED = 3  # deeper than this, the oldest parked request is dropped
PARKED_TURNS = 4  # a parked request not taken up within this many turns is dropped (the caller has moved on)


@dataclass
class Task:
    capability: str
    args: dict = field(default_factory=dict)
    status: str = "open"  # one of STATUSES
    turn: int = 0  # the turn that asked for it
    pending: dict | None = None  # parked: the open question code asked (v1's pending holder), restored on resume
    question: str = ""  # parked: the words of that question, said again on resume

    @property
    def lost_card(self) -> bool:
        """A lost or stolen card still to be blocked: it stays until it is blocked or the caller drops it."""
        return self.status == "parked" and is_lost_card(self.pending)


def is_lost_card(pending: dict | None) -> bool:
    """An open question of the lost-card steps (which card? shall I block it?): services/journeys.py `_lost_card`."""
    return bool(((pending or {}).get("then") or {}).get("lost"))


@dataclass
class AgentMemory:
    department: str = "general"
    language: str = ""
    turn: int = 0
    ledger: list[str] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    cut_off: list[str] = field(default_factory=list)  # what the caller had begun to ask when they stopped mid-sentence
    system_sha: str = ""  # the system message the last turn used (its text is kept on the record when it changes)

    @classmethod
    def from_dict(cls, d: dict | None) -> "AgentMemory":
        d = d or {}
        tasks = [Task(**{k: t[k] for k in Task.__dataclass_fields__ if k in t}) for t in d.get("tasks", [])]
        known = {k: d[k] for k in ("department", "language", "turn", "ledger", "cut_off", "system_sha") if k in d}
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

    def park(self, capability: str, pending: dict, question: str) -> None:
        if is_lost_card(pending):
            self.drop_lost_card()  # one at a time: the newest question is where that request stands
        self.tasks.append(Task(capability, {}, "parked", self.turn, pending, question))
        parked = [t for t in self.tasks if t.status == "parked" and not t.lost_card]
        for old in parked[:-MAX_PARKED]:
            self.tasks.remove(old)

    def unpark(self) -> Task | None:
        """The newest parked request still worth asking again, taken off the stack (older stale ones are dropped). A
        lost card goes first and never goes stale (call d53a29cd, 22 Dec: it was forgotten after a loan question)."""
        self.tasks = [t for t in self.tasks if t.status != "parked" or t.lost_card or self.turn - t.turn <= PARKED_TURNS]
        parked = sorted((t for t in self.tasks if t.status == "parked"), key=lambda t: t.lost_card)
        if not parked:
            return None
        self.tasks.remove(parked[-1])
        return parked[-1]

    def take_lost_card(self) -> Task | None:
        """The parked lost card, taken off the stack; None when there is none."""
        found = next((t for t in self.tasks if t.lost_card), None)
        self.drop_lost_card()
        return found

    def drop_lost_card(self) -> None:
        self.tasks = [t for t in self.tasks if not t.lost_card]

    def stack(self) -> list[dict]:
        """The task stack as the record and the log show it: each unfinished or parked request, what it waits for and
        the question code asks again. Values in `pending` are shortened (a card's last digits at most)."""
        return [{"capability": t.capability, "status": t.status, "turn": t.turn, "args": t.args,
                 "waiting_for": (t.pending or {}).get("kind"), "question": t.question[:160],
                 "pending": {k: (str(v)[:40] if not isinstance(v, (int, float, bool)) else v)
                             for k, v in (t.pending or {}).items() if k not in ("question", "at")}}
                for t in self.tasks]

    def view(self, still_open: list[str] | None = None, cut_off: list[str] | None = None) -> str:
        """What the model reads about the call so far (no values, no ids of the customer). `still_open`: the call's one
        list of open requests (services/agenda.py). `cut_off`: questions the caller talked over before any answer."""
        lines = [f"Department so far: {self.department}. Turn {self.turn}."]
        if self.ledger:
            lines.append("Earlier turns:\n" + "\n".join(self.ledger[-12:]))
        waiting = [t for t in self.open_tasks() if t.status != "parked"]
        if waiting:
            lines.append("Not finished: " + "; ".join(f"{t.capability} ({t.status})" for t in waiting[-3:]))
        parked = [t for t in self.tasks if t.status == "parked"]
        if parked:  # what it was, never its words (they name the caller's card)
            lines.append("Parked (code asks again after your answer; @do resume if the caller goes back to it): "
                         + "; ".join(t.capability for t in parked[-3:]))
        if still_open:
            lines.append("Still open (code offers these later): "
                         + "; ".join(f"{i}) {text}" for i, text in enumerate(still_open[:4], 1)))
        if cut_off:
            lines.append("Asked just now but never answered, because the caller went on speaking: " + " / ".join(cut_off[-2:]))
        return "\n".join(lines)
