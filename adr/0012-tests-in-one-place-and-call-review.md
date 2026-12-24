# ADR-0012: One test folder with cost limits, and a review after every call

- **Status:** Accepted
- **Date:** 2026-11-06, updated 2026-12-15
- **Deciders:** project owner
- **Was:** 0019, 0020, 0039

## Context

"Nothing may get worse" needs measuring after every change, but real LLM runs cost money. Tests lived in five places. The owner
also wants to know how each real call went.

## Decision

1. **All tests are in `tests/`,** by type and then part. One runner (`python -m tests run <suite>`) and one page (`/testing`).
2. **Paid runs have a mode:**

   | Mode | What happens |
   |---|---|
   | `replay` (default) | Only saved answers. A missing one is reported, never paid for |
   | `live` | Real calls up to `max_live_calls`, saved for replay |

   A saved answer belongs to the exact request, so a changed prompt is never judged on an old answer.
3. **Code checks results wherever it can.** A wrong card change or missed verification must be zero. Every bug from a real call becomes a
   test.
4. **After each call, code checks run** (disclosure, verification, unmasked data, errors, repeats). An LLM judge then scores it:
   every call in development (`JUDGE_MODE=all`); in production the risky ones plus 10% (`selective`). Its quotes are checked against the
   transcript.
5. **People review every critical finding.** The judge only suggests; nothing is changed because of it without the owner.
6. Test runs can't be started from the page in UAT or production (`TEST_RUNNER=off`).

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Our runner, saved answers, cost caps** | Most runs are free; QA can read and add tests | A small runner to maintain |
| Run everything on the real LLM | Simple | Cost and limits |
| Langfuse or a voice-testing product | Ready-made views | Data leaves the bank, or one more system; doesn't know our rules |
| Judge every production call | Full coverage | Cost grows with calls |

## Consequences

- **Harder:** the judge uses the same model as the agent on Bedrock, so people's labels matter.
- **Revisit when:** production volume is known (sample rate), or several teams need shared dashboards.
