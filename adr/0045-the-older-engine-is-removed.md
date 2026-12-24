# ADR-0045: The older engine is removed; every call runs on the one agent

- **Status:** Accepted
- **Date:** 2026-12-23
- **Deciders:** project owner

## Context

- ADR 0044 put every department on the one agent (Vaani). The older engine (two LLM calls and lists of words, "v1")
  stayed as a kill switch: `AGENT_ENGINE=v1`, and per department with `AGENT_DISABLED`.
- Two engines meant every fix was made twice, or missed in one. About 6,000 lines served only the older one.
- The owner asked for one engine and no stale code.

## Decision

The older engine is deleted: `understanding.py`, `registry.py`, `dialogue.py`, its three prompts, its ~130 fixed
sentences, the "is the caller finished?" LLM check in Pipecat, shadow mode and the code-vs-flow comparison on `/journeys`.
`AGENT_ENGINE`, `UNDERSTAND_MODEL` and `UNDERSTAND_MODE` no longer exist (a leftover line in `.env` is ignored).

What the older engine did that was still needed moved to the agent, with tests:

| Was only in the older engine | Now |
|---|---|
| An audit event for bank data read into an answer | A `data_read` event with the kinds of field, never the values |
| The check on figures written as words | `agent/checks.py` |
| Search again before saying "I don't have that" | A rule in the prompt; the second search uses the model's own English words |
| A department switched off fell back to the older engine | The caller is offered that team |

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Delete it now** | One place for each rule; one prompt to test | No old engine to fall back to |
| Keep it as a kill switch until measured in the office | A fallback | Two engines to keep correct; the fallback itself was drifting |

## Consequences

- **Easier:** one path per turn, one prompt, one set of checks.
- **Harder / costs:** the way back is a git revert (or the last commit with both, `0007822`), not a setting. The new prompt
  is **not yet measured on Bedrock or on live calls**: that is the first office step.
- **Unchanged:** card changes need a verified caller and code's own clear yes; figures only from the knowledge base or bank
  data; codes only by keypad; the switches that stop card actions or one department.
- **Revisit when:** never as an engine; a department can be switched off at any time.

## Links

ADR 0008 (code decides), 0024, 0040-0044, `brain/app/agent/`, `brain/app/departments/`.
