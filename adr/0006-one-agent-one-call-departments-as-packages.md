# ADR-0006: One agent, one LLM call per turn, departments as packages

- **Status:** Accepted
- **Date:** 2026-11-05, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0017, 0040, 0041, 0044, 0045

## Context

The first engine used two LLM calls in a row plus lists of words. In the office a caller waited 4–6 s outside the answer
itself. Word lists missed new phrasing: "Mera purse metro mein reh gaya, usme card tha" was not seen as a lost card.

## Decision

1. **One streamed call per turn** (Vaani). The model writes a short header (`@dept`, `@lang`, `@do`, `@reply`, `@also`), then
   the words. Code reads the header as it streams and decides. Search and the PII check start before the call.
2. **A department is a package:** `app/departments/<name>/` (code) and `content/departments/<name>/playbook.md` (text). The engine
   names no department. They follow the bank's product lines (`research/domain-map.md`).
3. **One mechanism for every open question** (`services/open_questions.py`). A plain yes or no is read by code; anything else by
   the one call. The caller's own request is asked again after a side question, at most twice. A lost card is never forgotten.
4. **Fraud words are a safety net** behind the model, not the front door.
5. **Transfers go to teams of people.** Code picks the team; the note goes with the call.
6. **Switches:** `AGENT_DISABLED` for a department or action; `AGENT_TOOLS=off` for answers from documents only.
7. **The older engine is deleted.** The way back is git (`0007822` has both).

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **One agent with department packages** | One call, one memory; each department is owned and tested on its own | One long prompt |
| A router LLM plus one agent per department | Short prompts | Two calls on every turn; memory lost between agents |
| Native tool calls | Standard | No words can stream before the tool call; differs per provider |
| Speech-to-speech model | Fastest | No text to check before it is spoken; no India data residency |
| Keep both engines | A fallback | Every fix made twice; the fallback was drifting |

## Consequences

- **Easier:** a new department is a folder and a playbook; new wording needs no code.
- **Harder:** all playbooks are in the prompt (about 5,300 tokens, cached). A test fails above 6,000: then send only the
  current department's playbook.
- **Revisit when:** that test fails, turns get slower, or one department's rules show up in another's answers.
