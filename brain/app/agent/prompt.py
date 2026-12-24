"""The messages of the one call, in cache order (Bedrock caches a stable prefix of 1,024+ tokens automatically):

1. system, the same on every turn of every call: style (answer_style, a release may edit it) + agent rules + the
   department index + the capability list + slot fields + every enabled department's playbook. Cached.
   The department is only known once the model has answered, so every playbook is in this cached part, kept
   short: a unit test holds the whole message under its budget (ADR 0006).
2. user, this turn only: call memory, holdings index (no values), passages, the last turns, the caller's words.

Every text here is masked: the caller's words went through the PII check, the holdings index has no values.
"""

from app.agent import departments
from app.agent.capabilities import for_prompt
from app.agent.memory import AgentMemory
from app.agent.slots import FIELDS, Slots
from app.domain import Hit
from app.services.content import current
from app.services.kbmeta import provenance
from app.services.runtime import for_prompt as for_journeys

RECENT_TURNS = 4


def language_line(lang: str) -> str:
    """Which language to write, decided in code from the caller's words. In the uncached part, last, because the rule in
    the system message was missed (smoke G2, 22 Dec: a Hindi question answered in English, then in Roman letters).
    How each language is spoken is in the catalogue (prompts.language)."""
    how = current().prompts["language"]
    return f"\n\nWrite your reply in {how[lang]}." if lang in how else ""


def _several(slots: Slots) -> str:
    """With two accounts, "₹1,240 and ₹82,350" doesn't say which is which (B2 and smoke L1, 22 Dec: 4 of 6 replies)."""
    for kind in ("acct", "fd", "loan", "cc"):
        if f"{kind}.2.last4" in slots.values:
            value = {"acct": "balance", "fd": "amount"}.get(kind, "outstanding")
            return ("They have more than one of a kind: say the last four digits slot of each one with its figure, in any "
                    f"language, e.g. {{{kind}.1.last4}}: {{{kind}.1.{value}}}, {{{kind}.2.last4}}: {{{kind}.2.{value}}}. "
                    "Never \"the first\" and \"the second\".\n")
    return ""


def static_system(names: list[str] | None = None) -> str:
    """`names`: the enabled departments (policy.enabled); all of them when not given."""
    prompts = current().prompts
    every = departments.all_departments()
    names = list(every) if names is None else names
    used = list(dict.fromkeys(c for n in names for c in every[n].capabilities))
    fields = "\n".join(f"- {k}.<n>: {v}" for k, v in FIELDS.items())
    index = "\n".join(f"- {n}: {every[n].about}" for n in names)
    rules = (prompts["agent"].replace("[[FIELDS]]", fields).replace("[[CAPABILITIES]]", for_prompt(used))
             .replace("[[DEPARTMENTS]]", index))
    playbooks = "\n\n".join(f"{n.upper()} PLAYBOOK\n{prompts[f'dept_{n}']}" for n in names)
    own = for_journeys(current())  # the product manager's live journeys; "" when there are none
    return f"{prompts['answer_style']}\n{rules}\n\n{playbooks}" + (f"\n\n{own}" if own else "")


def turn_text(question: str, memory: AgentMemory, verified: bool, slots: Slots | None, passages: list[Hit],
              history: list[dict], open_question: str = "", still_open: list[str] | None = None,
              cut_off: list[str] | None = None) -> str:
    parts = [memory.view(still_open, cut_off)]
    if verified and slots is not None:
        parts.append("The caller IS verified. Their holdings are below. You can answer about every one of them: write\n"
                     "the slot, e.g. {acct.1.balance}, and code says the value. Never say you don't have it.\n"
                     + _several(slots) + "Holdings:\n" + "\n".join(slots.index))
    else:
        parts.append("The caller is NOT verified: you know nothing about their own accounts.")
    if passages:
        parts.append(passages_text(passages, question))
    else:
        parts.append("Passages: none yet.")
    recent = history[-RECENT_TURNS:]
    if recent:
        parts.append("Last turns:\n" + "\n".join(f"Caller: {h.get('question', '')}\nYou: {h.get('shown') or h.get('answer', '')}"
                                                for h in recent))
    if open_question:
        parts.append(f"OPEN QUESTION (you just asked it; write @reply): {open_question}")
    else:
        parts.append("No question of code's is open: no @reply line (only \"unfinished\" if they stopped mid-sentence).")
    parts.append(f"Caller now: {question}")
    return "\n\n".join(parts)


def passages_text(passages: list[Hit], question: str = "") -> str:
    """Whole passages with their source and date (a rate card is long: its rows must all be there;
    office A2, 20 Dec: cut at 900 characters, the 2-year senior citizen row was missing and the model said so).
    Under a passage, a department may add a note from code (deposits: the rate row that covers the tenure asked)."""
    blocks = []
    for i, h in enumerate(passages, 1):
        note = departments.passage_notes(question, h.text) if question else ""
        blocks.append(f"[{i}] {h.section_path} ({provenance(h)})\n{h.text}" + (f"\n{note}" if note else ""))
    return "Passages:\n" + "\n\n".join(blocks)


def messages(question: str, memory: AgentMemory, verified: bool, slots: Slots | None, passages: list[Hit],
             history: list[dict], names: list[str] | None = None, open_question: str = "",
             still_open: list[str] | None = None, cut_off: list[str] | None = None) -> list[dict]:
    user = turn_text(question, memory, verified, slots, passages, history, open_question, still_open, cut_off)
    return [{"role": "system", "content": static_system(names)}, {"role": "user", "content": user}]


def result_text(capability: str, facts: list[str], passages: list[Hit], question: str = "", repeated: int = 0) -> str:
    """The second call's extra user message: what the capability found (facts and slot ids; passages for kb_search).
    `passages` are only the new ones; `repeated` counts those already shown in the first message (not shown twice)."""
    body = [f"Result of {capability}:"] + facts
    if passages:
        body.append(passages_text(passages, question))
    if repeated:
        body.append(("It also found " if passages else "It found only ") + f"{repeated} passage(s) already shown above. "
                    "Answer from all the passages if any of them answers the question; write @cannot only if none does.")
    body.append("Now answer the caller. Header lines first (no @do this time), then the answer.")
    return "\n".join(body)
