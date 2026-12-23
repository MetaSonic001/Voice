# ADR-0044: One agent for every department, and one way to handle any open question

- **Status:** Accepted
- **Date:** 2026-12-23
- **Deciders:** project owner

## Context

- Vaani (ADR 0040-0043) answered products, accounts, cards and loans. Fraud, payments, complaints, sales, priority
  banking and "talk to a person" still went to the older engine: two LLM calls and lists of words.
- Fraud words were caught by those lists before the model. "Mera purse metro mein reh gaya, usme card tha" was missed;
  "I found my lost card, please unblock it" started the lost-card steps.
- ADR 0043 let the model read a reply to a **card** question. "Which payment was it?", "Shall I raise a complaint?" and
  "Shall I connect you?" have the same problem and still used word rules. A fix per kind of question does not end.

## Decision

**1. Every department of the domain map is on the agent.** Each is a package (`app/departments/`) with a playbook. A new
capability wraps the bank steps that already existed and were tested (`services/journeys.py`); the steps did not change.

| Capability | Departments | What it does | Needs |
|---|---|---|---|
| `report_fraud` | fraud | Protect the card, find the payment, dispute, fraud team | Keypad code; a yes for each change |
| `report_problem` | payments, deposits, general | Look the payment up, offer to raise it | Keypad code; a yes |
| `request_status` | general | Open complaints and requests | Keypad code |
| `request_callback` | sales | A call back from the sales team | A yes |
| `connect_person` | every one | A person of the right team | Their own request, or a yes to our offer |

**2. One mechanism for every open question** (`services/open_questions.py`). It is one table: which department a question
belongs to, and whether it is asked again.

| The caller's reply | What happens |
|---|---|
| Clear in code (a plain yes or no, a named choice, "the second one") | No LLM call |
| Anything else | The one call reads it (`@reply`), whatever the question is about |
| They change the subject | The new question is answered; **their own request** is asked again (at most twice). **Our offers** (a person, a call back) are not chased |
| A lost card or an unknown payment is still open | It never goes stale, and is mentioned once more at goodbye |

The model's "yes" is enough where nothing on an account changes (a complaint, a transfer, a call back). A card change
still needs code's own clear yes (ADR 0042). That has not changed.

**3. Fraud words are a safety net, not the front door.** The model reads the sentence first. If three strong reports
(lost card, unknown payment, shared code) were filed as something else, code moves them to the fraud steps.

**4. After the keypad code, the waiting request runs at once.** Before, a second LLM call read the same words again.

**5. With the bank's systems down,** product questions are still answered, and a fraud report still reaches a person.

**The older engine stays for now**, as the kill switch (`AGENT_ENGINE=v1`) and for a department switched off with
`AGENT_DISABLED`. It is deleted once this is measured on the real model.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **All departments on one agent, tested bank steps underneath** | One call per turn; new words need no code; the parts that touch money are unchanged | A longer prompt |
| Keep fraud on word lists | Same result every time | Misses new phrasing; wrong alarms; two engines in one call |
| A separate agent per department | Short prompts | Routing and handing over cost another LLM call; topic changes get harder |
| Delete the older engine now | Least code | No way back before the real model is measured |

## Consequences

- **Easier:** a new department is a folder and a playbook. A new kind of question is one line in a table.
- **Harder / costs:** the fixed prompt grew from about 4,440 to 5,260 tokens (estimate; Bedrock caches it). A unit test
  holds it under 6,000. A caller who asks for a person now waits for one LLM call (word rules were instant).
- **Not measured yet:** the real model on this prompt. Packs `departments`, `replies`, `smoke` on Bedrock.
- **Revisit when:** the prompt nears its budget with the new knowledge base (then load only the current department's
  playbook), or the packs show fraud reports missed by both the model and the safety net.

## Links

ADR 0040-0043. `research/domain-map.md`. `tests/integration/brain/test_vaani_departments.py`,
`tests/conversation/packs/departments.yaml`. Changes ADR 0041: `Department.guarded` and `Capability.hands_over` are
replaced by the table in `open_questions.py` and `Capability.redirect`.
