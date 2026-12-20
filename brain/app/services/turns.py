"""What one turn produces: the events streamed to the caller (spoken sentences, the keypad step, the end) and the
final Reply. Shared by both conversation engines: v1 (`services/conversation.py`) and Vaani (`agent/`)."""

from dataclasses import dataclass, field


@dataclass
class Reply:
    trace_id: str
    session_id: str | None
    outcome: str  # answered | clarify | refused | needs_verification | handoff | smalltalk | out_of_scope | error
    intent: str
    language: str
    answer: str
    speech_text: str
    route: str | None = None  # what a later phase should do: auth_required | handoff
    reason: str | None = None  # why it was refused, if it was
    citations: list[dict] = field(default_factory=list)
    timings: dict = field(default_factory=dict)
    auth: dict | None = None  # verification step for the client: status, masked mobile, simulated SMS (never traced)
    handoff: dict | None = None  # the call now waits for a person: {id, department, name}


@dataclass
class TurnEvent:
    """`understood` (language/intent known), `sentence` (one checked sentence, ready to speak), `auth` (show the
    keypad / simulated SMS), `done` (final Reply)."""

    kind: str
    language: str = "en"
    intent: str = ""
    text: str = ""
    speech: str = ""
    reply: Reply | None = None
    auth: dict | None = None  # kind "auth": a verification step the client must show (keypad, simulated SMS)
    handoff: dict | None = None  # kind "handoff": stop the AI, play hold music, wait for a person


