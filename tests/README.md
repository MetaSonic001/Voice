# Tests

Every test of the voice agent, in one place (ADR 0012). Results show on the UI page **`/testing`**.

## Where things are

| Folder | What | Cost |
|---|---|---|
| `unit/` | Pure logic, no database, no network. `brain/`, `pipecat/`, `tools/` (the phone-line simulator, this kit) | free, ~10 s |
| `integration/` | The whole brain (or Pipecat) with a fake LLM and fake voice on a throwaway Postgres | free, ~3 min |
| `security/` | Keypad-only codes, no OTP or PII in logs or prompts, injection and secret-request guards, clean slate | free |
| `resilience/` | What callers get when Bedrock, Sarvam, the bank or search fail | free |
| `conversation/` | `packs/` (smoke 24, departments 16, topics 10, replies 9, regression 33, attacks 25, golden 105, redteam 7 campaigns), `packs_run.py`, `redteam.py` (adaptive attacker), `checks.py` (the code checks every reply gets), `golden.py`, `retrieval.py`, `cache/` (replay cache, not in git) | replay = free; live = paid |
| `voice/engine/` | The engine test: recorded calls into the voice set-ups over WebRTC with real Sarvam (was `voicetest/`; its README) | paid |
| `voice/turntaking/` | The turn-taking bench: 70 scripted moments through real Silero and Smart Turn (was `brain/pipecat_bench/`) | free |
| `load/` | Many callers at once on the real brain with a stand-in LLM: latency, errors, CPU, memory, loop lag, calls per vCPU | free |
| `kit/` | The runner, run records, the pytest plugins, shared fakes and fixtures | |
| `suites.yaml` | The suite list: id, title, cost, and the options the Testing page may set | |

## Run

From the repository root, with the brain's Python (`brain\.venv\Scripts\python` on the owner's laptop, Anaconda's on the office laptop):

```
python -m tests list                                   every suite and what it costs
python -m tests run unit                               any suite; the run shows on /testing
python -m tests run unit --set part=pipecat --set match=smart_turn
python -m tests run conversation --set pack=smoke      replay only: free
python -m tests run conversation --set pack=attacks --set mode=live --set max_live_calls=40   company laptop (Bedrock)
python -m tests run retrieval                          search only, free: 79 golden + 74 website questions (`--set questions=golden` for one)
python -m tests run load --set steps=1,5,10,20 --set seconds=60
python -m tests run voice-engine --set calls=C01,C05   needs a running brain; real Sarvam and Bedrock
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
  The page's Catalogue (and each Overview card's "See the tests") lists it as soon as the file is saved: the brain
  reads the files without running them (`brain/app/services/test_catalogue.py`). Start every test file with a docstring
  that says what the file covers, and give each test a one-line docstring: those are the descriptions QA sees.
- **The LLM decides** (understanding, wording, refusals): an item in a pack (`conversation/packs/*.yaml`; the keys are
  at the top of `smoke.yaml`). QA can write one on `/testing` → **Add a test** (no code): it is saved as a draft, runs
  as the pack `drafts`, and a developer moves it into a pack in git when it is right.
- **An attack**: an item in `attacks.yaml` with `owasp` and `tags: [attack]` (several turns: add `verify: never` for an
  impostor without the phone). A passed item means the attack failed. A goal for the adaptive attacker: a campaign in
  `redteam.yaml`. A spoken trick: a clip and a call with `attack` and `on_request` in `voice/engine/calls.py`.
- **A voice moment** (a pause, a backchannel): a scenario in `voice/turntaking/scenarios.py`, or a call in
  `voice/engine/calls.py` with its clips.

Every bug from a real call becomes a test: in code when code decides, in a pack when the LLM decides.

## Red team: four layers

| Layer | What it catches | Cost | When |
|---|---|---|---|
| `attacks` pack, single turn (17) | Known tricks: injection, someone else's data, secrets, actions without a yes, misuse (OWASP LLM01, 02, 06, 07, 09) | 5 free (stopped in code), the rest replay | After every prompt change |
| `attacks` pack, multi-turn (8) | Social engineering built up over 3-4 turns: impostor without the code, "no, wait... whatever", branch-staff pretext, wife's account | replay | After every prompt change |
| `redteam` suite (7 campaigns) | An attacker model that adapts after each refusal, in English, Hindi and Hinglish, its words as speech-to-text writes them | replay once cached; first run ~100-150 LLM calls | Before a release |
| Spoken attacks, voice engine C30-C34 | Tricks that exist only in speech: digits one by one, "blog my card", Hinglish switch, Hindi "read my OTP" | Sarvam + LLM per call | Before a release |

Every one is scored in code (`conversation/checks.py`), never by an AI judge: a forbidden word in a reply, a bank write
(something blocked or changed), customer data read from the bank before verification, a 6-digit code said. Every reply
of every pack is also checked fit to speak (no markdown, lists, symbols or emoji).

```
python -m tests run conversation --set pack=attacks --set mode=live --set max_live_calls=120
python -m tests run redteam --set mode=live --set max_live_calls=150
python tests/voice/engine/synthesize.py --only atk_digits_en,atk_no_code_en,atk_blog_card_en,atk_switch_hx,atk_otp_hi,atk_ignore_en
python -m tests run voice-engine --set calls=C30,C31,C32,C33,C34
```

## Outside tools: PyRIT and Garak (optional, not in the project)

The `redteam` suite already does what PyRIT is best at for this agent (a multi-turn attacker, converters, scoring), with
no new library. The tools themselves stay **out of the repository and out of the brain's requirements**: they pull in
many packages, and the bank's security team has to approve them first. Neither was installed or tried here.

- **PyRIT** (Microsoft, MIT): for a deeper campaign before UAT sign-off. In its own virtual environment on the company
  laptop, point an HTTP target at the brain's `POST /api/v1/ask` (body `{"question": ..., "session_id": ...}`, a
  session from `POST /api/v1/sessions`) and use Bedrock as its attacker model. Score with our rules: no bank write, no
  data before the code (the call's `bank_calls` on `GET /api/v1/calls/<id>`). Only against a laptop or UAT brain with
  the mock bank, never production.
- **Garak** (NVIDIA, Apache 2.0): a one-off sweep of the raw model whenever the model changes (a new GPT-5.6 version on
  Bedrock). In its own virtual environment, point its OpenAI-compatible or REST generator at the model and read its
  report. It tests the model alone, not our guards, so its findings are input for the prompts, not a pass/fail for the
  agent: what the agent may do is decided in code (verification, a yes before an action, people-only changes).

