# Baseline: where we stand, and the bar to beat (19–20 Dec 2026)

## 1. The vendors' recordings (AU's reference calls)

Three calls from `Usecase 3_BharatVoice/Recordings` (Rec1 2:08, Rec2_Eng 3:18, Rec3_Eng_Hin 3:11). Mono mix, so the
speakers were separated by voice pitch (agent ~200–230 Hz, caller ~135–165 Hz) and speech found with Silero.
**Measured by script, not listened to:** the gaps are reliable to about ±0.1 s; a few speaker labels may be wrong.
What was said was not transcribed (no free speech-to-text here).

| Call | Caller stops → agent starts (median) | Range | Agent talk vs caller talk | Longest agent turn |
|---|---|---|---|---|
| Rec1 | **3.6 s** | 3.1–5.0 s | 71 s vs 15 s | 24.5 s |
| Rec2_Eng | **2.8 s** | 2.4–4.2 s | 92 s vs 43 s | 14.0 s |
| Rec3_Eng_Hin | **2.8 s** | 2.5–3.6 s | 98 s vs 39 s | 14.8 s |

What it tells us:

- **The vendors answer in about 2.8–3.6 s, very evenly.** The evenness suggests a fixed end-of-speech silence wait
  (about 1–1.5 s) plus processing. They do not seem to use semantic end-of-turn.
- **They talk a lot:** 2–5× the caller's talk time, single turns of 14–25 s. On a phone, long monologues make callers
  interrupt or forget. Short answers with an offer of more is better practice (Twilio and others point to long replies
  as a cause of interruptions).
- **To beat them:** median under 2.0 s (ours: ~2.2 s on the 13 Dec voice test, so close), **no turn over 4 s** (we lose
  here today: Bedrock and search spikes), and shorter answers. Our plan target (P50 ≤ 1.5 s, P90 ≤ 2.5 s) beats them
  clearly.
- **Not judged yet:** correctness, tone, language switching, how they verify. That needs the words. Optional test **R1**
  in `office-tests.md` (removed, in git) transcribes them with Sarvam (about ₹5).

## 2. L1: hedged requests (office laptop, 19 Dec, 8 product questions on the running brain)

| Turn | Total | Understanding first token | Answer first token | Outcome |
|---|---|---|---|---|
| 1 | 26.2 s | **21.0 s → hedged, the second copy won** | — | clarify |
| 2–8 | 5.9–8.2 s | 0.68–1.50 s (median ~0.8 s) | 0.75–1.65 s (median ~1.2 s) | 3 clarify, 2 refused, 2 answered |

Findings:

1. **The hedge fired once and won.** On turn 1 Bedrock sent nothing for 21 s. The hedge should have fired at 1.8 s, and
   the copy then had its own wait. So a second copy helps when the first is stuck, but here it still took ~19 s more:
   **the spike was not independent per request** (it hit both). Keep hedging (cheap, one fired in 16 requests), but it
   is not the whole answer. The outside review's caution was right.
2. **The big new finding: ~4–6 s per turn is spent outside the LLM.** Turn 2: total 8.2 s, LLM ~2.3 s. Turn 3: total
   5.9 s, LLM ~1 s. The smoke run shows why: **query embedding took 4.8–27 s** (`slow query embedding`, ONNX runtime,
   4 threads), against ~0.1 s at warm-up. `steal_ms` was 0 and the stalls were small, so this is not the host taking
   CPU away. Something in the search step is pathological on the office laptop (the second brain inside the test
   container made it worse in the smoke run, but L1 had the same overhead alone). **Test S1** names it.
3. **Accuracy:** "Home loan documents" and "RD interest rates" were refused, "minimum balance" and "credit card annual
   fee" got a clarifying question. The KB has these. Likely the search timeout (3 s) leaving only keyword results.
   To check with S1.

## 2b. S1: where the L1 time went (stage probe, 20 Dec, free)

The turn runs these steps **one after another** (checked in `conversation.py`, `retrieval.py`):

| Step | L1 turns 2–8 | Note |
|---|---|---|
| PII model | 0.8–1.9 s (median ~1.6) | Before the LLM. Runs in parallel only with the history load |
| Understanding LLM | 1.2–1.5 s (turn 1: 21 s) | `cached=0` on turns 2–8 (3,361 on turn 1): prompt cache not hitting inside the call. To check |
| Search | **3.0 s on 7 of 8 turns = the timeout** | Query embedding took 2.6–3.7 s; past `SEARCH_TIMEOUT_S` 3 the turn went on with keyword results only (`dense_stuck_at: embedding`) |
| Answer LLM (first word) | 0.75–1.65 s | |

Sum for turn 8: 1.1 + 1.2 + 3.0 + 1.5 ≈ 5.4 s = its `first_reply_ms` 5,368. So the 4–6 s outside the LLM is **search
waiting ~3 s (embedding too slow) + the PII model ~1.5 s, all in series.**

- **Accuracy follows from it:** 7 of 8 turns searched with keywords only. The two refusals (`not_in_sources`: home
  loan documents, RD rates) and the clarifications most likely come from this, not from the KB or the LLM.
- **Why the embedding takes ~3 s** (bge-m3 ONNX, 4 threads; ~0.1 s expected) is still unknown. The brain's own
  `slow query embedding` log lines say whether it was computing (cpu_ms ≈ wall_ms), waiting, or reading from disk: S3.
- **S2 (`docker stats`, idle):** brain 3.32 GB of 7.4 GB and **57% CPU while idle**, UI 134 MB, DB 62 MB. Something
  in the brain is busy with no call running. To find out with S3.

## 3. B1a: smoke pack on Bedrock (first run ever on Bedrock)

| Result | Number |
|---|---|
| Pass | **22 / 24 (91.7%)** (was 19/24 on the test LLM, 17 Nov) |
| Failed | `A1-balance-and-deduction` (two requests in one turn), `D1-fd-rule-then-offer` (figure check refused an FD answer, then handed to deposits) |
| Turn time | P50 3.5 s, P95 11.7 s (includes the slow embeddings) |
| Understanding | P50 1.55 s, P95 2.72 s |
| LLM requests | 30 (cap 60), prompt tokens 94k of which **40k cached (43%)**, completion 6k |

Both failures are the kind the new design targets: two requests in one turn, and a KB figure the check could not tie to
a passage.

## 4. AU's files

Byte-for-byte the same as `Sample Questions/` in the repo (checked by SHA-256): problem statement, dummy data, the four
KB files and the rate sheet. `Test Cases.docx` is the same file as our `Sample Questions.docx`. AU's folder has no
`CC KB.docx`; ours does. **The only new material is the three recordings.**
