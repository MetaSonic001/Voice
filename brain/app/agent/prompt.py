"""The messages of the one call, in cache order (Bedrock caches a stable prefix of 1,024+ tokens automatically):

1. system, the same on every turn of every call: style (answer_style, a release may edit it) + agent rules + the
   capability list + slot fields. Cached.
   With three departments their rules are short (~250 tokens), so all of them are in this cached part: the
   department is only known once the model has answered. Past ~6 departments, only the current one's rules would
   go here (a second, per-department cached block).
2. user, this turn only: call memory, holdings index (no values), passages, the last turns, the caller's words.

Every text here is masked: the caller's words went through the PII check, the holdings index has no values.
"""

from app.agent.memory import AgentMemory
from app.agent.policy import DEPARTMENTS
from app.agent.slots import FIELDS, Slots
from app.agent.tenure import row_note
from app.capabilities import for_prompt
from app.domain import Hit
from app.services.content import current
from app.services.kbmeta import provenance

RECENT_TURNS = 4


def static_system() -> str:
    prompts = current().prompts
    fields = "\n".join(f"- {k}.<n>: {v}" for k, v in FIELDS.items())
    rules = prompts["agent"].replace("[[FIELDS]]", fields).replace("[[CAPABILITIES]]", for_prompt())
    departments = "\n\n".join(prompts[f"dept_{d}"] for d in DEPARTMENTS)
    return f"{prompts['answer_style']}\n{rules}\n\n{departments}"


def turn_text(question: str, memory: AgentMemory, verified: bool, slots: Slots | None, passages: list[Hit],
              history: list[dict], facts_line: str = "") -> str:
    parts = [memory.view()]
    if facts_line:
        parts.append(f"Caller details: {facts_line}")
    if verified and slots is not None:
        parts.append("The caller IS verified. Their holdings are below. You can answer about every one of them: write\n"
                     "the slot, e.g. {acct.1.balance}, and code says the value. Never say you don't have it.\n"
                     "Holdings:\n" + "\n".join(slots.index))
    else:
        parts.append("The caller is NOT verified: you know nothing about their own accounts.")
    if passages:
        parts.append(passages_text(passages, question))
    else:
        parts.append("Passages: none yet.")
    recent = history[-RECENT_TURNS:]
    if recent:
        parts.append("Last turns:\n" + "\n".join(f"Caller: {h.get('question', '')}\nYou: {h.get('answer', '')}"
                                                for h in recent))
    parts.append(f"Caller now: {question}")
    return "\n\n".join(parts)


def passages_text(passages: list[Hit], question: str = "") -> str:
    """Whole passages with their source and date, as v1 gives them (a rate card is long: its rows must all be there;
    office A2, 20 Dec: cut at 900 characters, the 2-year senior citizen row was missing and the model said so).
    Under a rate table, code names the row that covers the tenure the caller asked about (agent/tenure.py)."""
    blocks = []
    for i, h in enumerate(passages, 1):
        note = row_note(question, h.text) if question else ""
        blocks.append(f"[{i}] {h.section_path} ({provenance(h)})\n{h.text}" + (f"\n{note}" if note else ""))
    return "Passages:\n" + "\n\n".join(blocks)


def messages(question: str, memory: AgentMemory, verified: bool, slots: Slots | None, passages: list[Hit],
             history: list[dict], facts_line: str = "") -> list[dict]:
    user = turn_text(question, memory, verified, slots, passages, history, facts_line)
    return [{"role": "system", "content": static_system()}, {"role": "user", "content": user}]


def result_text(capability: str, facts: list[str], passages: list[Hit], question: str = "") -> str:
    """The second call's extra user message: what the capability found (facts and slot ids; passages for kb_search)."""
    body = [f"Result of {capability}:"] + facts
    if passages:
        body.append(passages_text(passages, question))
    body.append("Now answer the caller. Header lines first (no @do this time), then the answer.")
    return "\n".join(body)
