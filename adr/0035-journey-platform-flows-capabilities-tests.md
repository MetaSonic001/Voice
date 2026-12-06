# ADR-0035: Journeys as tested flows over code capabilities, with a legacy / shadow / live switch

- **Status:** Accepted (pilot: Balance and hold, Block a card)
- **Date:** 2026-12-01
- **Deciders:** project owner

## Context

ADR 0032 made every fixed sentence editable on `/journeys`. But the product manager (PM) still could not:

- see the branches (which sentence is said when);
- try a change before publishing it;
- make a new sentence or a new rule;
- add a journey.

Checks only looked at placeholders and figures, not at whether a journey still makes sense. The logic sat in Python,
so a wording change and a logic change were tied together.

Tools like Dialogflow CX, Copilot Studio and Rasa CALM split this the same way: code does the work (tools and
actions); the designer owns the flow (steps, conditions, responses); tests and a test pass gate the release.

## Decision

A journey can be an **authored flow**: steps (`say`, `ask`, `use`, `branch`, `each`, `handover`, `goto`, `end`,
`legacy`) stored in the catalogue next to the wording. Steps call **capabilities**: Python functions that read the
bank or do an action and return typed fields. Code still decides what is allowed:

- an action needs a verified caller;
- an action runs only on the "yes" path of the `ask` that confirms it;
- a flow is stopped after 200 steps.

The **validator** blocks the following:

- broken links and missing "else" routes;
- unknown fields and operators;
- unfilled blanks;
- consent in the wrong place;
- loops with nothing said;
- unreachable steps.

Each authored journey has a **mode**:

| Mode | Who answers | Flow's role |
|---|---|---|
| `legacy` | Python code | none |
| `shadow` | Python code | flow runs too; the difference is recorded on the trace |
| `live` | flow | anything the flow hands back or fails on goes to the code |

The two pilots ship as `legacy` (Balance) and tests-only (Block a card). The PM moves them to shadow, then live.

Also part of this decision:

- **Phrases:** reusable pieces such as the account name, with variants by rule.
- **PM responses:** new sentences, ids `pm.*`, which may not contain figures.
- **Custom intents:** added to the understanding prompt only when published and running. Without any, the prompt is
  byte-for-byte unchanged.
- **Saved tests:** a request as understood, with expectations on what is said, not said, disclosed and done. No LLM
  call; runs in milliseconds.
- **Coverage, and a code-vs-flow comparison:** 7 demo callers × 11 requests × 3 languages.
- **Publish gate:** validator errors or a failing critical test block publishing. The test evidence is stored with the
  release (migration 015).
- **Draft testing:** the console's "Test the draft" switch, with actions simulated; a release stays pinned to a call
  across turns.
- **"Why this was said":** each trace records the sentence ids and the flow steps and rules that fired.
- **AI copilot:** a reviewer (findings, suggested tests) and a drafter (a proposed journey as a change set that code
  validates). It only suggests; the PM applies.
- **Capability requests:** the PM asks developers for a missing building block; status open → … → resolved.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Flows over capabilities, switch per journey, tests gate publishing** | PM owns behaviour and wording; code keeps permissions and figures; can migrate one journey at a time and compare first | Two ways to answer a journey during migration; the engine and validator are new code to maintain |
| Keep journeys in Python, only wording editable (ADR 0032 as is) | Nothing new | PM can't change logic or add journeys; every change needs a developer |
| Let the LLM run journeys from a written description | Very flexible | Not predictable or testable enough for a bank; figures and permissions could drift |
| Buy a flow tool (Dialogflow CX, Copilot Studio) | Mature editor | Data leaves our stack; another vendor for AU's security team; does not reuse our mock bank, checks or audit |

## Consequences

- **Easier:**
  - the PM can see, change, test and release a journey without a developer;
  - a capability is written once and reused;
  - each answer can be explained from its trace.
- **Harder / costs:**
  - only two journeys are authored; the rest are still code ("Create an authored version" shows this);
  - the validator and engine must stay strict;
  - copilot calls cost LLM tokens, and only when pressed.
- **Not changed:**
  - the understanding prompt and latency, when no custom intent is published;
  - the code path for every `legacy` journey.
- **Revisit when:** the pilots have run in shadow on real calls with no differences. Then migrate the next journeys,
  or drop the flow path if the PM doesn't use it.

## Links

- Code:
  - `brain/app/services/capabilities.py`, `flows.py`, `runtime.py`, `flowtests.py`, `copilot.py`, `usage.py`;
  - `brain/app/migrations/015_journey_platform.sql`;
  - `ui/components/journeys/workspace.tsx`, `flow-editor.tsx`, `journey-test.tsx`, `libraries.tsx`.
- Related: ADR 0032 (catalogue and releases), ADR 0033 (languages).
