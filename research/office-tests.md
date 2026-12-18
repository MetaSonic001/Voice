# Tests for the office laptop

Only these, in this order. Each says what it costs and what decision it feeds. Nothing paid runs on the owner's laptop
(Groq quota). Paste the outputs back into the chat.

Cost words: **free** (no paid API), **small** (a handful of Bedrock / Sarvam calls), **medium** (tens to ~150 LLM
conversations, capped).

## Now: one script

```powershell
powershell -ExecutionPolicy Bypass -File research\scripts\run-office-tests.ps1
```

It runs L1 (by script, no manual calls: 8 product questions through the brain's text API) and B1a, and prints and
saves the results under `research\results\`. At most ~76 Bedrock requests. B1b and V0 are **dropped for now**: the
regression pack is folded into the ~150-conversation set (B2), and the bench waits for Phase 2.

## The tests in detail

| Id | What | How | Cost | Feeds |
|---|---|---|---|---|
| **L1** | Does hedging fire, and does the second copy win? | After a brain rebuild with the current code, make **5 normal test calls** (mix of KB and balance questions). Then on `/calls`, each call's Speed & cost tab, or the brain log lines for `understand_llm` / `answer_llm`: `ttft_ms`, `hedged`, `hedge_winner` | small (5 calls) | Keep / retune / switch off `LLM_HEDGE_AFTER_MS` |
| **B1a** | Baseline: smoke pack on Bedrock (never run there) | `python -m tests run conversation --set pack=smoke --set mode=live --set max_live_calls=60` | medium (24 conversations, capped at 60 LLM calls) | The "before" number for correctness |
| **B1b** | Baseline: regression pack | `python -m tests run conversation --set pack=regression --set mode=live --set max_live_calls=120` | medium (33 conversations, capped) | Same |
| **V0** | Turn-taking bench, all scenarios | The bench command from earlier (tester container, `run_bench.py pipecat`) | free if it uses the stand-in recogniser (it does for the turn logic); check the log for any Sarvam calls | Bench B and D problems before Phase 2 |

Afterwards these runs are cached, so replaying them later is free.

## Later (scripts to be written in Phase 2, after you agree the plan)

| Id | What | Size | Cost | Feeds |
|---|---|---|---|---|
| **L2** | Bedrock first-token time vs prompt size: the same question with ~1k, 3k, 6k, 10k input tokens, 10 times each, spread over a day | 40 requests | small | Whether one bigger call beats two smaller ones (plan §5.3) |
| **L3** | Only if L2 says Luna's wait is the floor: 2–3 other `in.` models on the same 10 requests | 20–30 requests | small | A faster model for the one call |
| **V1** | One Sarvam STT piece per turn vs today, on the 8 engine-test clips | 16 short STT sessions | small (about the cost of `sarvam-check`, ~₹2–5) | Cleaner transcripts vs ~100–150 ms |
| **V2** | TTS first audio: Pipecat vs built-in on the same sentences | ~20 TTS requests | small | Where the extra 200 ms goes |
| **C1** | CPU under load: 3 and 5 calls at once with a stand-in LLM (`load/` suite) | local only | free | Calls per pod on EKS |
| **B2** | The full ~150 conversation set on v1 (Phase 1 baseline) and then on v2 (Phase 3) | ~150 conversations each | medium, run twice in total | The go / no-go numbers |

## Rules

- Run each test once unless its result is unclear. Use the cache (`replay`) for any repeat.
- Note the time of day: Bedrock's wait changes through the day.
- Don't compare these numbers with the owner's laptop (AGENTS.md).
