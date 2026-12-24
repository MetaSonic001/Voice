# Tests for the office laptop

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0045).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

> 23 Dec: L1, S4, S5 and R1 are finished and their scripts were removed (git history has them). Still here: `agent_probe`,
> `vaani_probe`, `conversation_probe`, `latency_probe`.

Cost words: **free** (no paid API), **small** (a handful of Bedrock / Sarvam calls), **medium** (tens of
conversations, capped). Paste outputs back into the chat.

## Done

| Id | Date | Result | Where |
|---|---|---|---|
| L1 hedging probe | 19 Dec | Hedge fired 1 of 16, won (21 s stall); 4–6 s per turn outside the LLM | `baseline.md` §2 |
| B1a smoke on Bedrock | 19 Dec | 22/24; P50 turn 3.5 s; embeddings 5–27 s; 43% prompt cache | `baseline.md` §3 |
| S1 stage probe | 20 Dec | Search hit the 3 s timeout on 7/8 turns (embedding 2.6–3.7 s) + PII 0.8–1.9 s, in series | `baseline.md` §2b |
| S2 docker stats | 20 Dec | Brain 3.3 GB, 57% CPU while idle | `baseline.md` §2b |
| S3 slow-embedding logs + idle CPU | 20 Dec | Embedding wall = its own CPU time (3.6 s), 4 threads busy, no disk reads; idle CPU 4–17% | `baseline.md` §2b |
| S4 search probe | 20 Dec | bge-m3 alone: 66–119 ms median at 1–8 threads (4 threads 105 ms); one 2.7 s outlier after a 20 s pause (8 threads); PII model 31 ms. Slow only inside the brain: something competes for the CPU, or the cores sleep between turns | below |
| A1 agent format (Bedrock) | 20 Dec | 4/5: Luna said "I don't have your balance" with the slots in front of it; first token 0.4–1.9 s, cache hit from the 5th call. Prompt fixed (verified holdings wording, feminine Hindi forms) | below |
| A1 again | 20 Dec | 5/5; first token 0.4–1.6 s; feminine Hinglish ("karti hoon") | — |
| A2 Vaani end to end | 20 Dec | All 7 turns on Vaani. First words 0.9–1.4 s (2.4 s on the first call); PII 50–156 ms; search ready in 44–224 ms except the first query after idle (1.85 s, cpu = wall). Balance with slots right. But all 3 product questions said "I don't have it": passages were cut at 900 characters (fixed: whole passages, as v1) | — |
| A2 again | 21 Dec | T2 (RD rate) refused by Vaani with the colleague offer: right, the RD rate is not in the KB (SQL check). T3-T6 went to v1: the pending colleague offer sent every later turn to v1 (fixed). v1 also refused the 2-year senior FD | — |
| A2 third | 21 Dec | All turns on Vaani. 2-year senior FD 7.50% (right row; code now names the row, agent/tenure.py). Home loan documents: a second "let me check" counted as an answer (fixed: held back, refusal). Search missed 350 ms on 4 turns and PII took 1.4 s: CPU contention on the laptop; own-data turns no longer wait for search | — |

| A1 departments | 21 Dec | 7/7; first token 0.6–1.2 s | — |
| A2 departments | 21 Dec | Cache: **0 on every turn's first call** (fixed 22 Dec: Responses API). "Hello" took an LLM call; after a colleague offer, "What is my account balance?" got the offer again; the 2-year senior FD refused (A1 said 7.60%) with no record of why; the side question's answer asked a question of its own, so the block wasn't re-asked (by design). All fixed or recorded 22 Dec | — |

| A2 v2 | 22 Dec | Route `responses` on every call; cached 3,301 on first calls from turn 3; first token 0.6–1.1 s. Wrong: 2-year senior FD refused (the rate row never reached the model), lounge access refused with passages, "Please block my debit card" taken as yes to a colleague offer. All three fixed the same day | — |

| R1 route test | 22 Dec | Converse 13/14, first token median 944 ms (worst 3,986); Responses 13/14, 988 ms (worst 2,083); whole reply 1,034 vs 1,022 ms. A tie in speed and answers. Responses stays the default: only it reuses the fixed prompt across turns in a live call (cost) | — |
| A2 v3 (first try) | 22 Dec | T1-T3 PASS (greeting in code; Rs 25,000; Rs 100), then the script stopped: "₹" arrived as "?" (Windows PowerShell pipes as ASCII). Scripts fixed | — |

| A2 v3 | 22 Dec | **10/11**. Only fail: gold-loan processing fee, a keyword-ranking fault (reproduced and fixed offline, see the tracker) | — |

| A2 v3 again | 22 Dec | 10/11: gold loan fixed; "which account?" asked as "the first or the second one?" (now asked by code) | — |
| A2 v4 | 22 Dec | **11/11**. First words 1.7-4.5 s, 8 turns hedged (Bedrock slow at the time: the first copy won 7 times) | `vaani-office-findings.md` |

## Next office session: one sitting, five tests, about 120 LLM calls (well under a dollar)

| Step | Test | What it decides | LLM calls |
|---|---|---|---|
| 1 | **B2 on Vaani** (`compare_probe.py`): 15 questions, each its own call | Is Vaani right on a wider set than A2? Its median speed | ~30 |
| 2 | **Conversations** (`conversation_probe.py`): C1 KB -> card block -> "I want a personal loan" instead of yes/no -> block asked again -> no; C2 transactions -> which account -> KB -> balance -> block -> no; C3 Hinglish | Back and forth, topic switches, the task stack, memory across turns; every turn prints header, decision and stack | ~25 |
| 3 | **B2 on v1** (`AGENT_ENGINE=v1`) | Is Vaani at least as good and as fast as v1? The merge decision; also v1 with the shared fixes | ~30 |
| 4 | **Tools off + reasoning** (`AGENT_TOOLS=off`, `LLM_REASONING_SUMMARY=auto`, `conversation_probe.py` plays T) | KB answers still work; own data, a block and fraud each get "can't do that" + the right team; the reasoning summary shows up in the log and the UI | ~6 |
| 5 | **Voice** (both back to normal): C40 automated (Edge TTS caller: KB, block, code, loan, no), then the 10 live lines below | Speech in and out on a whole conversation; what text tests can't show | ~30 |
| (only if slow) | Route test right after a run whose median first words is over 1.5 s | Whether Responses is slower than ConverseStream when Bedrock is busy | 28 |

Merge `vaani` into `main` after this session if B2 Vaani >= B2 v1, C1-C3 pass and the voice calls are fine.

## V1 live voice calls through Vaani

**V1 (about 10 minutes, ~20 LLM calls).** Vaani stack running (brain 8100, console http://localhost:3100), the main
stack stopped so the two don't compete for the CPU and the audio ports. Console > Voice menu: Pipecat. Speak each
line, wait for the answer, then check the call on `/calls` (its Speed & cost tab):

| # | Say | Expect |
|---|---|---|
| 1 | "Hello" | the greeting, fast |
| 2 | "What is the minimum balance for the Platinum savings account?" | Rs 25K (said as twenty-five thousand) |
| 3 | "FD rate for senior citizens for two years?" | 7.50% |
| 4 | "Mera account balance kitna hai?" | Hinglish reply; asks for the keypad code; enter it; both balances |
| 5 | "Show me my last three transactions" | which account, by last four digits; then the list |
| 6 | Interrupt an answer halfway with "wait, stop" | it stops speaking and listens |
| 7 | "Please block my debit card" | which card; confirmation; say "what's the gold loan processing fee?"; fee; the block asked again; say "no" |
| 8 | "Someone took money from my account" | the fraud journey (v1) |
| 9 | "I want to talk to a person" | the hand-over line |
| 10 | Silence for 10 seconds | a reprompt |

Write down for each: right or wrong, and anything that sounded odd (numbers, Hindi words, pauses).

## Earlier: A2 v4 (same script), expected 11/11

## Earlier: A2 v3 again (the route test is done)

Since 22 Dec every product question in A1, the route test and A2 is one the knowledge base answers, with the answer it
must contain (a refusal is a fault). A1's passage is the real rate card row (7.50%), not made-up test data.

| Id | What | Cost | Command (Vaani folder) |
|---|---|---|---|
| **R1 route test** | The 7 A1 turns on ConverseStream and on the Responses API, alternating, twice. Keep Responses only if it passes as many and its median first token is no slower; else `BEDROCK_STREAM_API=converse` becomes the default | 28 LLM calls | `Get-Content research\scripts\route_probe.py \| docker compose exec -T brain python -` |
| **A2 v3** | Same call, KB-backed questions (Platinum minimum balance Rs 25K, RD minimum Rs 100, 2-year senior FD 7.50%, lounge access, gold-loan processing fee Rs 750 as the side question). Prints PASS/FAIL per check and a score | about 14 LLM calls | `Get-Content research\scripts\vaani_probe.py \| docker compose exec -T brain python -` |

## Earlier: A2 again (22 Dec fixes)

| Id | What | Cost | Command (Vaani folder) |
|---|---|---|---|
| **A2 v2** | The same call. Check: every line says `Bedrock route: responses`; "cached" above 0 on the first call from turn 2; T1 "Hello" no LLM call; T5 balance asks for the keypad code (not the colleague offer); a refused turn prints the passages it saw; after the lounge side question, the block is asked again, then "no" | about 12 LLM calls | `Get-Content research\scripts\vaani_probe.py \| docker compose exec -T brain python -` |
| If the route says `converse` | The Responses API was refused: `docker compose logs brain \| Select-String "Responses API refused"` shows why | free | — |

## Earlier: departments (ADR 0041, 21 Dec): A1 and A2 again, then B2

The departments are now deposits, cards, loans, digital, investments and general (no more products / accounts), and
cards can block, unblock and switch channels (confirmed in code). The format changed, so the model must be checked
again before the B2 comparison.

| Id | What | Cost | Command (Vaani folder, normal PowerShell) |
|---|---|---|---|
| **A1 departments** | Does Luna pick the right department and write `card_action`? 7 turns straight to Bedrock | 7 LLM calls | `Get-Content research\scripts\agent_probe.py \| docker compose exec -T brain python -` |
| **A2 departments** | One call of 8 turns: greeting, 3 product questions, balance (keypad code), transactions, a card question, a card block, a side question while it waits (task stack: the block must be asked again), then "no" (the demo card is never changed). Check the "cached" column from turn 2 on | about 11 LLM calls | `Get-Content research\scripts\vaani_probe.py \| docker compose exec -T brain python -` |
| CPU probe, B2 | As before (`cpu_probe.py`, `compare_probe.py`); B2 only when the owner is happy with the design | free, ~30 calls | below |

## Earlier: the Vaani folder (one time, then the three tests below)

Steps and exact commands: `vaani-office-setup.md`. Run one stack at a time (memory).

| Id | What | Cost | Command (Vaani folder, normal PowerShell) |
|---|---|---|---|
| **S4** | Is the embedder slow because its memory goes cold, or because of threads? Times bge-m3 with 4, 2, 1 and 8 threads, back to back and after pauses; prints a VERDICT | free | `docker compose stop brain` then `Get-Content research\scripts\search_probe.py \| docker compose run --rm --no-deps -T brain python -` then `docker compose start brain` |
| **A1** | Does GPT-5.6 Luna follow Vaani's output format? 5 typical turns straight to Bedrock; code's checks run on each reply | 5 LLM calls | `Get-Content research\scripts\agent_probe.py \| docker compose exec -T brain python -` |
| **A2** | Vaani end to end: one call of 6 turns (3 product questions, greeting, balance with the keypad code, transactions) through search, PII, the mock bank and Bedrock | about 8 LLM calls | `Get-Content research\scripts\vaani_probe.py \| docker compose exec -T brain python -` |
| Z1 | ZDR and logging (AU's AWS admin, not us) | — | `compliance.md` §1 |

Paste the whole output of each back. Groq (owner's laptop, 20 Dec): A1 5/5 after two fixes, first token 160–290 ms.

## Later (scripts written when the phase starts)

| Id | What | Cost | Feeds |
|---|---|---|---|
| R1 | Transcribe the three vendor recordings with Sarvam (about 8.5 minutes of audio) | about ₹5 | What they say, how they verify, language switching; scenarios for the set |
| L2 | Bedrock first token vs prompt size (~1k/3k/6k/10k tokens × 10) | small | One call vs two |
| L3 | Fallback model in India (Terra or an `in.` Claude) on the same 10 requests | small | D8 fallback |
| V1 | One STT piece per turn vs today (8 clips) | ~₹2–5 | Cleaner transcripts |
| V2 | TTS first audio, Pipecat vs built-in | small | 440 → 250 ms |
| C1 | CPU under 3 and 5 calls at once (stand-in LLM) | free | Calls per EKS pod |
| B2a / B2b | Conversation set part 1 on v1, then on v2 | medium, twice | Phase 1 baseline, Phase 3 exit |

## Rules

- Run each once; repeats use the cache (`replay`). Note the time of day.
- **One brain at a time** on the office laptop. The test container starts a second brain in-process, so stop the
  running brain before a pack run if memory is short.
