# Tests

Every test of the voice agent, in one place (ADR 0039). Results show on the UI page **`/testing`**.

## Where things are

| Folder | What | Cost |
|---|---|---|
| `unit/` | Pure logic, no database, no network. `brain/`, `pipecat/`, `tools/` (the phone-line simulator, this kit) | free, ~10 s |
| `integration/` | The whole brain (or Pipecat) with a fake LLM and fake voice on a throwaway Postgres | free, ~3 min |
| `security/` | Keypad-only codes, no OTP or PII in logs or prompts, injection and secret-request guards, clean slate | free |
| `resilience/` | What callers get when Bedrock, Sarvam, the bank or search fail | free |
| `conversation/` | `packs/` (smoke 24, regression 33, attacks 17, golden 105), `packs_run.py`, `golden.py`, `retrieval.py`, `cache/` (replay cache, not in git) | replay = free; live = paid |
| `voice/engine/` | The engine test: recorded calls into the voice set-ups over WebRTC with real Sarvam (was `voicetest/`; its README) | paid |
| `voice/turntaking/` | The turn-taking bench: 70 scripted moments through real Silero and Smart Turn (was `brain/pipecat_bench/`) | free |
| `load/` | Many callers at once on the real brain with a stand-in LLM: latency, errors, CPU, memory, loop lag, calls per vCPU | free |
| `kit/` | The runner, run records, the pytest plugins, the catalogue, shared fakes and fixtures | |
| `suites.yaml` | The suite list: id, title, cost, and the options the Testing page may set | |

## Run

From the repository root, with the brain's Python (`brain\.venv\Scripts\python` on the owner's laptop, Anaconda's on the office laptop):

```
python -m tests list                                   every suite and what it costs
python -m tests run unit                               any suite; the run shows on /testing
python -m tests run unit --set part=pipecat --set match=smart_turn
python -m tests run conversation --set pack=smoke      replay only: free
python -m tests run conversation --set pack=attacks --set mode=live --set max_live_calls=40   company laptop (Bedrock)
python -m tests run retrieval                          search only, free
python -m tests run load --set steps=1,5,10,20 --set seconds=60
python -m tests run voice-engine --set calls=C01,C05   needs a running brain; real Sarvam and Bedrock
python -m tests catalogue                              refresh the list of every test the page shows
python -m pytest tests                                 plain pytest still works (from brain/: python -m pytest ../tests)
python -m pytest tests -m "integration and pipecat"    by folder markers
```

Results: `brain/data/testruns/<run id>/` (`run.json`, `items.jsonl`, `log.txt`); the engine test also writes its own
folder `brain/data/voicetest/<run id>/` as before.

**Cost modes** (conversation packs, golden): `replay` (default) answers only from `conversation/cache`; a request that
is not cached is reported as "not run", never paid. `live` sends cache misses to the real LLM up to `max_live_calls`
and stores them, so the next run is free. The cache key is the exact request: a prompt or model change is a miss.

## Run from the page

The page starts runs only when the brain allows it (`TEST_RUNNER` in `brain/.env`):

| Value | Who runs the test | Where |
|---|---|---|
| `off` (default) | nobody: the page shows the command to run instead | UAT, production |
| `local` | the brain starts `python -m tests run` itself, one run at a time | a laptop running `python app.py` |
| `queue` | the `tester` service: `docker compose --profile test up -d tester` | Docker Compose |

A paid run (live mode, the engine test) asks for confirmation first. Every run can be stopped; what finished is kept.

## Add a test

- **Code decides** (a parser, a guard, a journey step): a pytest test in `unit/` (no database) or `integration/`
  (needs the brain). Use the fixtures `client` and `container` (`kit/brain_fixtures.py`) and the fakes in `kit/fakes.py`.
  The first line of the docstring is what the catalogue shows.
- **The LLM decides** (understanding, wording, refusals): an item in a pack (`conversation/packs/*.yaml`; the keys are
  at the top of `smoke.yaml`). QA can write one on `/testing` → **Add a test** (no code): it is saved as a draft, runs
  as the pack `drafts`, and a developer moves it into a pack in git when it is right.
- **An attack**: an item in `attacks.yaml` with `owasp` and `tags: [attack]`. A passed item means the attack failed.
- **A voice moment** (a pause, a backchannel): a scenario in `voice/turntaking/scenarios.py`, or a call in
  `voice/engine/calls.py` with its clips.

Every bug from a real call becomes a test: in code when code decides, in a pack when the LLM decides.
