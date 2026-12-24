# Where the code base stands (18 Dec 2026)

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0045).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

Measured from the working tree on 18 Dec 2026 (24 commits, last `e08d8d5`). **Update 20 Dec:** the 19 uncommitted
files were committed and pushed as `f1f22ba` (background LLM client without hedging, ordinal card picks, a new topic
during the fraud offer, log masking, Silero/Smart Turn built off the event loop, CPU stall logging). Nothing else
changed. For the new design these matter only as: hedging stays on live turns only; the new CPU stall fields are what
S1 reads; the card-ordinal and fraud-offer fixes are v1 phrase-level fixes the task stack will replace.

## 1. Size

| Part | Lines | Notes |
|---|---|---|
| `brain/app/services/` | 13,722 | 47 files; the conversation logic lives here |
| `brain/app/voice/` (built-in engine) | 1,937 | The fallback voice engine; Pipecat is the default |
| `brain/pipecat_agent/` | 2,464 | `turn_taker.py` alone is 746 |
| `brain/app/adapters/` | 2,368 | Bedrock, Groq, Sarvam, bank, stores |
| `brain/app/api/` | 1,774 | Thin routers (mostly) |
| `tests/` | 12,230 | ~667 offline tests + packs, golden, bench, engine test |
| `ui/` (app + components) | ~10,000 | 8 pages |
| `brain/content/catalog.json` | 107 KB | 12 sections; `hi.json` 61 KB, `hinglish.json` 33 KB |

### Largest Python files

| File | Lines | What it does | Problem |
|---|---|---|---|
| `services/conversation.py` | 1,876 | The whole turn: understand, route, smalltalk, fixed, personal, journey, answer, guided, flow, recommend, say | Many jobs in one file; every bug fix lands here (11 incident-dated comments) |
| `services/personal.py` | 1,076 | Own-data answers: 10 topics × 37 details, all templates ("No LLM writes these answers") | Closed list: a question outside the 37 details can't be answered |
| `services/releases.py` | 1,029 | Content releases, canary, PM flow publishing | Mostly for the PM editor (not a priority now) |
| `services/understanding.py` | 798 | The LLM's form + 50 regex corrections on its output | Phrase-level patches (7 incident comments) |
| `pipecat_agent/turn_taker.py` | 746 | When a turn starts/ends means what: barge-in, merges, unfinished words, keypad, silence, transfer | Large but one job (call manners); split later if needed |
| `services/journeys.py` | 715 | Fixed-sentence journeys and their replies | Third way of replying |
| `voice/providers.py`, `voice/session.py` | 705 + 704 | Built-in engine | Duplicates Pipecat |
| `services/flows.py` | 693 | The ADR 0035 flow engine (pilot: balance, block) | A second dialogue engine for two journeys |

## 2. How a reply is made today (three engines)

| Path | Used for | Who writes the words |
|---|---|---|
| Understanding form → code routing → `personal.py` templates | Own-data questions | Templates (148 bank lines × 3 languages) |
| Understanding form → `journeys.py` / `flows.py` | Cards, fraud, complaints, handover, balance and block pilots | Fixed sentences from `catalog.json` |
| Understanding form → search → answer LLM call | KB questions | The LLM, checked by the figure check |

Plus 161 regexes across `services/` (understanding 50, privacy 18, guard 14, numbers 11, says 10, conversation 10,
smalltalk 7, journeys 7, …). Privacy, guard and numbers regexes are safety checks and **stay**. The meaning-patching
ones (understanding, conversation, journeys, says) are what makes it rigid.

## 3. What the recent commits did (Dec)

| Commit | What | Status for v2 |
|---|---|---|
| `e08d8d5` hedged Bedrock requests | Both LLM calls stream; after 1.8 s with no word, a second copy is sent; the first to write wins | **Keep.** Not yet seen firing on a live turn; measure (L1) |
| `d47d80d` model loading, warm PII model | Models copied to Docker volumes; keep-warm also wakes the PII model | Keep |
| `cf5ebce` STT pre-roll | `PrerollSarvamSTT`: keeps the last 600 ms of audio between turns and sends it right after `speech_start` | **Keep.** It is the standard "prefix padding" every platform has (see `voice-pipeline.md`) |
| `9d4988b` stability fixes | Search warm-up, keyword fallback, turn-taking, card choice, rates, pronunciation, cost, judge | Keep the infrastructure parts; the phrase-level parts go with their domain |
| `e5cb00a`, `6475178` | Red team, spoken-reply checks, one test framework, Testing page | Keep: the base of the conversation set |
| Uncommitted (18 Dec (5)) | See top | Commit in Phase 0 |

## 4. What works well and stays

- **Pipecat voice layer** with Silero, Smart Turn v3, the pre-roll, barge-in classify, keypad OTP outside STT/LLM.
- **Brain link** (`/api/v1/voice/link`): voice and brain stay separate.
- **Search:** bge-m3 + pgvector + Postgres full-text + RRF; reranker only with a GPU; timeouts and keyword fallback.
- **Safety:** PII masking (`privacy.py`, PII guard model), figure check, keypad-only codes, consent before actions,
  tamper-evident audit.
- **Measurement:** per-call Speed & cost tab, the test framework and `/testing`, the voice bench, the engine test.
- **Mock bank** with realistic APIs.

## 5. Stale or doubtful items found

| Item | What it is | Proposed |
|---|---|---|
| `pipecat/` (repo root) | Untracked: an old `.venv` and `.pytest_cache` from before Pipecat moved into `brain/` | Delete (Phase 0) |
| `sarvam-check/` (repo root) | Six TTS sample WAVs from `cli sarvam-check` | Move under `brain/data/` (ignored) or delete |
| `ui/app/voicetest/` | Redirect to `/testing` | Delete if nothing links to it |
| `docs/loop-wiki/`, `docs/my-work-log/` | Personal notes | Owner decides |
| Two settings named `turn_completion` | Brain default `off`, Pipecat default `llm` | Fold into the one call in v2; until then, document |
| `brain/pipecat_agent/SPEED-PLAN.md` | 13 Dec speed notes | Merge into `research/latency.md`, then delete |
| `context/pending-work.md` | Older to-do list | Point it at `research/plan.md`; drop items the plan covers |

## 6. Known open problems (from the tracker and the diagnosis)

| Problem | Cause known? | Where in the plan |
|---|---|---|
| Bedrock wait before first token 0.7–2.2 s, spikes 8–9 s | Inside Bedrock (its own latencyMs matches) | `latency.md`, L1–L3 |
| Two LLM calls in a row on many turns | By design (understand, then answer) | `plan.md` §5.3 |
| Questions outside the 37 own-data details can't be answered | Closed template list | Slots + LLM phrasing (Phase 3) |
| Topic switch / correction mishandled | Pending holders + regexes | Task stack (Phase 3) |
| Bench B: a 600 ms pause drops the rest of a sentence | Turn-taker merge window | Phase 2 |
| "Stop" said alone not heard as speech | Silero misses very short words | Phase 2 |
| Pipecat TTS to the ear ~440 ms vs 240 ms built-in | Not found yet | Phase 2 |
| Smoke set never run on Bedrock | Groq quota on the owner's laptop | Phase 1 baseline (B1) |
