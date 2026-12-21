# ADR-0040: Vaani: one streamed LLM call per turn for products and accounts, with code-owned slots, policy and state

- **Status:** Proposed. Its departments (products, accounts, general) are replaced by ADR 0041's department
  packages (deposits, cards, loans, digital, investments, general); the one-call design here is unchanged.
- **Date:** 2026-12-20
- **Deciders:** project owner

## Context

Office measurements on Bedrock (`research/baseline.md` §2, §2b, §3) showed where a turn's time goes in v1:

| Stage (in series) | Time |
|---|---|
| PII check | 0.8–1.9 s |
| Understanding call (JSON) | 1.2–1.5 s (21 s once) |
| Search (query embedding alone 2.6–3.7 s; 3 s timeout hit on 7 of 8 turns) | 3.0 s |
| Answer call | 0.75–1.65 s to first token |

So a caller waited 4–6 s outside the answer itself, and search often timed out to keyword-only results, which caused
refusals. v1 also routes every question through a large hand-written decision tree (`conversation.py`, ~1,800 lines)
that is hard to extend. The plan (`research/plan.md`) asks for a faster, more agentic agent that keeps the
deterministic parts: verification, figures, permissions, PII.

## Decision

Add a second conversation engine, **Vaani** (`brain/app/agent/`, `brain/app/capabilities/`), switched on with
`AGENT_ENGINE=vaani`. It handles three departments now: **products** (rates, fees, rules from the KB), **accounts**
(the verified caller's own data, read only) and **general** (greetings, small talk). Everything else goes to v1
unchanged, before a word is said.

1. **One streamed call** writes a short header, then the spoken words:
   `@dept products` / `@lang hinglish` / `@do transactions {"count": 3}` / words. Code reads the header as it
   streams and decides; the words go to speech sentence by sentence.
2. **Search starts early**, on the caller's raw text, beside the PII check, with a wait budget
   (`AGENT_SEARCH_WAIT_MS`, 350 ms). Its passages go into the same call. If they are not ready, the model asks for
   `kb_search` and a second call answers.
3. **Slots, not values.** The model sees only an index of holdings (`acct.1: savings, ending 0001, balance …`
   without the figure) and writes `{acct.1.balance}`. Code fills the value. Bank figures never reach the model.
4. **Policy in code** (`agent/policy.py`): department, verification, which capability may run, risk and injection
   words. The model can only ask; code decides.
5. **Capabilities in a registry** (`capabilities/registry.py`): `kb_search`, `transactions`, `verify`. Each has an
   argument schema, a verified-only flag and a timeout. A new one is one small file.
6. **Every sentence is checked** before it is spoken: unsafe output, the figure check (every number must come from a
   passage, a slot or the caller's words), and slot names.
7. **Call memory is code-owned** (`agent/memory.py`, kept in `CallState.agent`): the department, one ledger line
   per turn and open tasks. No model-written summary.
8. **Language is decided by code** from the caller's own words (`services/language.py`, the same rule as v1).

`AGENT_ENGINE=v1` (the default) is the kill switch: Vaani is not built at all.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **One streamed call with a text header (chosen)** | One round trip; first words stream at once; works the same on Bedrock and Groq; header is read by plain code | Our own small format to keep; a model that ignores it falls back to v1 |
| Native tool calls (function calling) | Standard | A tool call cannot stream words before it; two round trips for most turns; differs per provider |
| Keep v1, tune each stage | No new code | Still two LLM calls in series; the tree keeps growing |
| LangGraph or another agent framework | Ready-made loops | New dependency the bank must approve; hides the control flow; no gain over ~300 lines |
| Speech-to-speech model (GPT Realtime, Gemini Live) | Lowest latency | No data residency in India today; slots and the figure check are hard to enforce on audio |

## Consequences

- **Easier:** a product answer is one call; adding a capability or department is a small file plus a prompt file in
  `brain/content/prompts/`; bank figures cannot be invented or leaked to the model.
- **Harder / costs:** two engines live side by side until Phase 4 moves the other departments; the header format
  must be checked on each new model (`research/scripts/agent_probe.py`, 5 calls).
- **Revisit when:** a department needs multi-step actions (cards, complaints), when Bedrock offers streamed tool
  calls with text first, or when the office conversation set shows Vaani worse than v1 on accuracy.

## Links

- `research/plan.md` (Phase 3), `research/decisions.md` (D1–D15), `research/baseline.md`
- Code: `brain/app/agent/`, `brain/app/capabilities/`, `brain/app/services/language.py`, `passages.py`, `turns.py`
- Tests: `tests/unit/brain/test_agent.py`, `tests/integration/brain/test_vaani_agent.py`
- Related: ADR 0035 (journeys over capabilities), ADR 0039 (tests)
