# ADR-0011: Wording, prompts and journeys live in one catalogue, changed through releases

- **Status:** Accepted
- **Date:** 2026-11-26, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0032, 0033, 0035

## Context

Fixed sentences, prompts and team settings were spread over the code, so every wording change needed a developer. The product
manager should own them, try a change, and roll it out safely.

## Decision

1. **One catalogue in git** (`brain/content/`): `catalog.json` (English, tree, settings), one file per language, prompts and
   playbooks. Code reads it through `services/content.py`.
2. **Changed on `/journeys` as releases in Postgres.** One draft at a time; a published release never changes. It can go to
   1–50% of new calls first, then all, or be rolled back. A call keeps its release to the end.
3. **People write English.** The LLM writes Hindi and Hinglish once, into the draft, never during a call. Code checks blanks,
   figures, script, and that nothing asks for an OTP or PIN.
4. **Locked parts always come from git:** the agent's rules and playbooks, grammar lists, pronunciation.
5. **A journey can be a flow** (say, ask, use, branch …) over functions in code. Code keeps the permissions. Errors or a failed
   critical test block publishing. Flows are `legacy` (only in tests) or `live`; the "shadow" mode was removed with the older engine.
6. `python -m app.cli content-export` writes the live release back to git.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Git + releases in our Postgres** | No new service; history, small rollout and rollback | We maintain the code |
| Wording in Python | Nothing to build | A developer for every change |
| Translate during the call | One language to store | One more LLM call; bank figures sent to it |
| A CMS, or Dialogflow / Copilot Studio | Ready-made editor | A new vendor to approve; doesn't know our checks |

## Consequences

- **Harder:** a new sentence is added to the catalogue and each language file. A new language is kept ready but not spoken until
  speech supports it.
- **Revisit when:** staff sign-in arrives (add an approver).
