# ADR-0005: The LLM understands and phrases; code decides, and checks every sentence

- **Status:** Accepted
- **Date:** 2026-11-03, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0006, 0008, 0024

## Context

A bank agent must never invent a fee, rate or rule, or act because someone talked the model into it. An LLM can be tricked,
can misread, and can pick the wrong tool or customer. In published tests (τ-bench), agents that must follow policies fail more
than half of the tasks.

## Decision

1. **Code owns** permissions, which bank calls run, verification, consent, language and transfers. The model can only ask.
2. **Every sentence is checked before it is spoken:**
   - each figure must come from a passage, the caller's own data or the caller's words;
   - no request for an OTP, PIN, CVV or card number;
   - no web address that isn't in the sources.
3. **Bank figures never reach the model.** It writes `{acct.1.balance}` and code fills the value in.
4. The model answers, asks one missing detail, says that sources disagree, or says it doesn't have it. It searches again before
   the last one.
5. Trick instructions ("ignore your rules") are caught in code before the LLM.
6. **Broad question → short answer and an offer of more.** Specific question → that detail.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Model asks, code decides and checks** | Rules can't be talked away; testable offline | Some correct paraphrased numbers are blocked (a safe failure) |
| Prompt rules only | No code | Can't be enforced |
| The model runs tools itself | Flexible | Wrong tool, wrong customer; hard to audit |
| A second LLM checks the answer | Catches more than numbers | One more call on every answer |
| Fixed templates for bank data (used until 23 Dec) | Exact | Stiff; slots give the same safety with natural wording |

## Consequences

- **Harder:** the figure check proves a number is *in* the sources, not that it is the *right* one. Source rules
  ([0004](0004-knowledge-base-any-files-checked-first.md)) and the test packs cover that.
- **Revisit when:** never for permissions.
