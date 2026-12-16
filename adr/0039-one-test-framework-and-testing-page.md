# ADR-0039: One test framework in `tests/`, one runner, and the Testing page

- **Status:** Accepted
- **Date:** 2026-12-15
- **Deciders:** project owner

## Context

By mid-December the voice project's tests lived in five places, each run its own way, with results in three
different places:

| Where | What | Results |
|---|---|---|
| `brain/tests/` (+ `pipecat/`) | 582 offline tests (fake LLM and voice, throwaway Postgres) | Terminal only |
| `brain/evals/` | Smoke set, regression pack, golden set, with the replay cache (ADR 0019) | Markdown and JSON files |
| `brain/pipecat_bench/` | 70 turn-taking scenarios (real Silero and Smart Turn) | JSON files |
| `voicetest/` | Real calls into both voice engines | The Engine test page (`/voicetest`) |
| `gateway/test_call.py` | A live SIP call | Terminal |

Problems:
- No paid run had a cost cap, and the voice test is never replayed.
- A one-line change ran all 582 tests (about 4 minutes): pure-logic and database tests were not separated.
- The brain image carried test data (`COPY brain/evals`).
- Nobody outside the team could see which tests exist.
- There was no load test, no red-team set beyond basic injection, and no fault-injection suite beyond `test_resilience.py`.

The owner wants:
- one place for all tests;
- tests run and read from the UI;
- QA able to see and add tests;
- the existing voice-test results kept visible.

## Decision

1. **One folder at the repository root, `tests/`, grouped by type, then by part:**
   - `unit/`, `integration/`, `security/`, `resilience/`: pytest;
   - `conversation/`: answer packs (smoke, regression, golden, attacks);
   - `voice/`: the engine test from `voicetest/` and the turn-taking bench from `pipecat_bench/`;
   - `load/`: the capacity test.

   Inside each, subfolders by part: `brain/`, `pipecat/`, and so on. The folder sets the pytest marker, so nobody has
   to remember it.
2. **One small toolkit, `tests/kit/`** (standard library plus what the brain already installs):
   - the suite list;
   - one run record per run, written to `brain/data/testruns/<run>/`: `run.json`, `items.jsonl`, `log.txt`;
   - a pytest plugin that reports progress;
   - the catalogue of every test;
   - the runner, `python -m tests run <suite>`, and a worker that runs queued runs.
3. **Every paid run has a cost mode.**
   - `replay` (the default): answers come only from the replay cache. A cache miss is reported, never paid for.
   - `live`: real calls up to `max_live_calls` (`--set max_live_calls=N`); after the cap the rest of the run is replay only.
4. **The Testing page (`/testing`) replaces the Engine test page.**
   - Overview of every suite, the test catalogue, run history with per-test history, and comparing two runs.
   - Run detail per suite; the voice-engine view is kept whole.
   - Starting a run, with its cost mode, when the brain allows it (`TEST_RUNNER=local` or `queue`; default `off`,
     never on in UAT or production).
   - `/voicetest` redirects to `/testing`. Past voice-test runs stay where they are (`brain/data/voicetest/`) and are
     listed with the rest.
5. **The brain image keeps only the answer packs it needs** for `/journeys` (`tests/conversation/packs` → `/app/testpacks`).
   It no longer copies `brain/evals`.

ADR 0019's tiers and replay cache stay as they are: this ADR changes where tests live and how they are run and read.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **One `tests/` folder, our own small runner, the Testing page** | One place, one way to run, results visible to QA; no new library; the voice view kept | Moving files touches Docker, compose, docs; a runner to maintain (small) |
| Keep the five places, only add a page | No moves | Still five ways to run; QA can't find tests; the brain image keeps test data |
| Adopt a hosted or open-source eval platform (Langfuse, Pipecat Evals, LangWatch Scenario, commercial voice-testing products) | Ready-made views | Data leaves the bank (hosted ones); none knows our bank rules or both engines; Pipecat Evals bypasses our transport; a new dependency for the security team |
| Allure or pytest-html reports | Familiar test reports | Only for pytest; no packs, voice or load; another tool |

## Consequences

- **Easier:**
  - one command and one page for every kind of test;
  - a fast unit loop;
  - cost caps on every paid run;
  - QA can browse, run and draft tests;
  - new suites plug into the suite list.
- **Harder / costs:**
  - paths changed: `brain/tests` → `tests/unit|integration|...`, `brain/evals` → `tests/conversation`, `voicetest/` →
    `tests/voice/engine`, `brain/pipecat_bench` → `tests/voice/turntaking`;
  - commands in AGENTS.md and the READMEs were updated with the move.
- **Revisit when:**
  - several teams need shared traces or dashboards across projects (then a platform such as Langfuse);
  - CI needs a hosted test report.

## Links

- `tests/README.md`, `tests/kit/`
- ADR 0019 (tiers and replay cache), ADR 0020 (after-call review), ADR 0036 (the engine test)
