# Capabilities, policy and call state (draft)

> **Since 23 Dec (ADR 0044):** every department is on the agent, including fraud, payments, complaints, sales and a
> transfer to a person. Where this document says a turn "goes to v1", or that fraud words are caught before the model, or
> that only card questions are "guarded", read ADR 0044 instead.

**Status:** built (ADR 0041, 0044); the older engine is gone (ADR 0045). Drafted for Phase 1. Each capability will become one entry in `brain/app/capabilities/registry.py` (plain
Python dataclasses; no new library). Names are proposals.

## 1. What a capability is

An operation the agent can run: a read, a search, an action or a handover. Not an intent label. Each has a contract:

| Field | Meaning |
|---|---|
| `name` | e.g. `fd_list` |
| `department` | From `domain-map.md` |
| `what` | One line; this is what the LLM sees |
| `args` | Typed arguments, e.g. `fd: FD reference (optional)` |
| `access` | `public`, `verified`, `verified+consent`, `people_only` |
| `result` | The facts it returns, with slot names (`fd.<n>.amount`, `fd.<n>.maturity_date`, …) |
| `failures` | `not_found`, `source_down`, `not_allowed`, `ambiguous` (each has a locked line or a rule) |
| `source` | Mock bank system, KB search, rate table, ticket desk, handover |

## 2. First list

| Capability | Dept | Access | Source | Today's code |
|---|---|---|---|---|
| `kb_search` | any | public | search (pgvector + FTS) | `retrieval.py` |
| `rates` | deposits, loans | public | **structured rate table** (new, from the rates PDF) | rates come through search today |
| `fact_sheet` | deposits, cards, loans | verified | mock bank `customer(cif)` | `personal.py` reads |
| `transactions` | deposits, cards | verified | mock bank (filters: period, amount, direction, keyword) | `personal.py` |
| `charges` | deposits, cards | verified | mock bank | `personal.py` |
| `card_block` | cards, fraud | verified+consent | mock bank `update_card` | `capabilities.py` `card_change` |
| `card_unblock` | cards | verified+consent | mock bank | `journeys.py` (confirm the rule with AU) |
| `card_controls` | cards | verified+consent | mock bank | `capabilities.py` `card_plan` |
| `ticket_raise` | general | verified (or not, confirm) | service desk port | `journeys.py` complaints |
| `lead_take` | sales | public | service desk | `journeys.py` sales |
| `handover` | any | always | desk / transfer | `journeys.py` handover |
| `verify_start` | identity | public | keypad flow | `auth.py` |

`fact_sheet` is read once, right after verification, and kept for the call (refreshed after any action). That is what
lets one LLM call answer most own-data questions (plan §5.3).

## 3. Policy matrix

| Rule | Applies to | Enforced by |
|---|---|---|
| No own data before verification | every `verified*` capability and the fact sheet | code, before the capability runs and before the LLM sees any fact |
| Explicit "yes" to a read-back of the exact action | `verified+consent` | code: a guarded step; only a clear yes counts (code reads yes/no; the LLM can say "unclear") |
| People only | close FD, payments, limits, address / mobile change, refunds (AGENTS.md) | code: capability does not exist; the LLM can only offer `handover` |
| Fraud first | any mention of unauthorised use, lost card, shared OTP | code: priority interrupt; block offered first |
| A person on request | "talk to a person" anywhere | code: priority interrupt |
| OTP / PIN never spoken or seen | keypad | code, voice layer (unchanged) |
| Figures only from data or KB | every reply | slots + figure check |

## 4. Call state

```
CallState
├── verified, language, risk flags (fraud seen, repeated failures)
├── fact_sheet (after verification)
├── tasks: a stack, top = current
│     Task(capability, args, status: open | waiting_answer | waiting_consent | waiting_code | done, guarded: bool)
├── open_question (what the agent last asked, for fast yes/no/number answers in code)
└── said (what was already told, so it is not repeated)
```

| Event | What happens |
|---|---|
| New request, current task not guarded | Push on top; the paused one is offered back once when the new one is done |
| New request, current task guarded (waiting code or consent) | Ask: "Shall I stop X and do Y?" |
| Fraud or "a person" | Jump to top at once, whatever the state |
| Correction | Change the current task's args; re-run |
| Cancel | Pop the current task |
| Two requests in one turn | Push both, fraud first, then in the caller's order |

This replaces the pending holders in `conversation.py`, the special cases in `agenda.py` and `dialogue.py`, and the
topic-switch regexes in `understanding.py`.
