# Progress tracker

**Where we are now.** Read this first, then `pending-work.md`. After every meaningful change, add what was done, the
numbers, what needs a restart and the next step. Keep it short: move old entries to
[`progress-archive.md`](progress-archive.md), the full dated history from 4 to 23 Nov, which is not updated.

## Where we are (25 Nov 2026)

- **Built and working:**
  - the text and voice agent (English, Hindi, Hinglish);
  - RAG with a figure check;
  - keypad verification (the OTP never goes through speech-to-text, the LLM or logs);
  - mock-bank answers, card actions with a "yes", complaints, fraud first steps, several questions in one sentence;
  - hand-over to `/desk`, post-call review and judge, a tamper-evident call audit with encrypted recordings;
  - the call record file after each call;
  - the `/bench` page.
- **Now:** ready for **UAT on AWS EKS**, agreed with AU's infra team (ADR 0013, `deploy/README.md`):
  - one ECR repository with `brain-<v>` and `ui-<v>`;
  - one `m7i.xlarge` node, 1 brain pod, 1 UI pod;
  - an internal ALB: `/api/*` → brain, everything else → UI;
  - RDS PostgreSQL 16/17 with pgvector, 20 GB;
  - S3, Secrets Manager, CloudWatch Logs, Bedrock GPT-5.6 Luna;
  - about ₹37,800 a month with GST (Google Sheet, tab UAT).
- **Development moves to the company laptop:** Bedrock, Docker Postgres with pgvector, no GPU.

## Live state

- **18 Dec (5) first office call with hedging (b7f369eb): fixes.** No hedge fired on a live turn. (1) **Hedging only where a caller waits:** the one hedge came after hang-up, on the call judge (whole transcript, the costliest copy). The judge, hand-over summary, copilot and translations now use `Container.background_llm` (a second Bedrock client with hedging off; the same object when hedging is off or in tests). (2) **"पहली card" asked again:** "which card?" now reads ordinals against the cards it read out (`actions.listed`, kept in the pending question): first / second / third / last, Hindi feminine forms (पहली, दूसरी, pehli, dusri), "pehle wala" (a bare "pehle" = "before" is not a pick); the payment pick uses the same reader. (3) **A loan request taken as a question about the fraud:** while the fraud team is offered, a reply naming another bank topic (loan, balance, FD...; `says.topics_named`) is now a new request for the LLM. (4) **Log masking hid non-personal numbers:** brain logs keep numeric values in `data` as they are (timings, sizes, counts; text is still masked); the shared masker no longer masks digits inside a hex hash or after a decimal point, nor a date with a time; Pipecat's masker keeps `*_ms`-style measurements, units (Hz, bytes), session UUIDs and timestamps (PINs before "Ms" still masked). (5) **Call set-up 7.2 s:** its breakdown had been masked, so the cause is not measured. Found and fixed: Silero and Smart Turn were built on the event loop for each call (0.2-0.4 s here, freezing every live call's audio meanwhile; `/alerts` took 735 ms then); now built in a thread (`pipeline.call_models`), and the speech code and models are warmed at start-up (`pipeline.start_warm`, ~0.8 s in a background thread). The next office call's `call set up` line shows the real split. (6) **Slow query embedding (1,450 ms):** analysis in chat; the log now adds `process_cpu_ms`, `steal_ms`, `cpu_stall_ms`, `memory_stall_ms` (Linux) to tell a starved host from a slow model. Tests: new `tests/unit/brain/test_journey_replies.py`, masking cases, ordinal integration test; **666 of 667 pass**; the one failure (`test_false_barge_ins_resume_the_agent[900-noise]`, a timing test) passed 3/3 when rerun alone, with and without these changes. **Needs a brain rebuild** (`docker compose up -d --build brain`). Next: on the office laptop, one call; read `call set up` and any `slow query embedding` line.
- **18 Dec (4) hedged Bedrock requests (the owner chose this over a model comparison; the early opener was left out).**
  - **What:** both LLM calls are now streamed. If Bedrock has sent no word after `LLM_HEDGE_AFTER_MS` (1800, 0 = off), the same request is sent once more; the first copy to start writing is kept and the other is closed (`adapters/bedrock.py`, `_race`). The understanding JSON is read from the streamed tool input. If a model's streamed JSON doesn't parse (reported for gpt-oss on Bedrock), that model is read whole from then on, hedged on time (1.8 s + 1 s). An error before any word fails at once, with no second copy.
  - **Recorded:** `hedged`, `hedge_winner`, `hedge_prompt_tokens`, `streamed`, `ttft_ms` on `understand_llm` / `answer_llm`. The cost on `/calls` counts the extra copy's input as uncached (the most it can cost), and the call summary counts hedges (`hedged`). Not shown in the UI yet.
  - **Expected:** 4-9 s waits become about 2.5-3.5 s. My estimate: 10-25% of requests get a second copy, adding about 15-20% to the LLM bill (₹34-44k a month at 4 lakh calls at $0.11 / $0.55 per million tokens; the US price found online is twice that). **Not measured yet.**
  - **Checked:** 8 new tests (`tests/unit/brain/test_bedrock_hedge.py`); the Bedrock adapter tests were changed to the streamed JSON. Offline tests **657 pass** (4 min 16 s). Not run against real Bedrock (no Bedrock on the owner's laptop).
  - **Needs a brain restart.** **Next, office laptop:** a few calls, then count `hedged` and compare `understand_ms` / `llm_ttft_ms` with the 18 Dec numbers. Also check the first call's log for "streamed JSON did not parse" (then Luna is read whole and hedged only on time).
- **18 Dec (3) where the slow replies and slow starts come from (office laptop, measured).**
  - **LLM:** almost all the understanding time is inside Bedrock (its own `latencyMs` within 50-600 ms of our wait; 0 retries; connection fine). Reasoning effort makes no difference (low / none / unset, all 1-4 s; `minimal` is rejected by GPT-5.6 Luna). Streamed: writing ~200 tokens takes 0.5-0.8 s at ~350 tokens/s, steady; the **wait before the first token** swings 0.66-2.15 s (and 8-9 s in calls). So a shorter JSON saves at most ~0.3 s; the fix is a faster model, hedged requests or capacity. Next: compare `in.` models (Haiku 5.5, GPT-5.6 Terra, Kimi K3.1) on the same test.
  - **PII model:** 0.04-0.36 s warm, 2.0-2.3 s on the first turn after idle. Now woken with the search model (`main.py` `_warm_once`, every 30 s while idle; a fixed text). New unit test.
  - **Startup:** the models are read from the Windows folder at 80 MB/s (bge-m3 30 s, PII model 7 s); ONNX's own optimisation costs nothing extra (29.5 s with, 30.3 s without), and a saved optimised copy is hardware-specific, so it was not built. `compose.yaml`: a one-shot `models` service copies `brain/models` and `utils/pii_guard_v1` into Docker volumes (newer files only); the brain reads them there (a copy on the container's own disk loaded in 7.2 s; that copy was the optimised one, so the plain model may take a little longer). Not yet run on the office laptop. EKS unaffected. **Needs `docker compose up -d` (first copy ~40 s).**
- **18 Dec first words lost by speech-to-text: found and fixed.** Sarvam realtime (endpointing="manual") transcribes only audio sent after our `speech_start`. Pipecat sends it when Silero is sure speech began, 0.35-0.45 s after the first sound, while the audio before it was already streamed and ignored. So the first word of every turn, and the first word after every short pause, was lost ("What is the minimum balance" -> "Is the minimum balance", "FD pe interest" -> "Pay interest", "Mere account" -> "Account", "sorry, a 3 year FD" -> "Three. | 3 year FD"). This was the "Pipecat loses the first word" seen on 13 Dec. Fix: `pipecat_agent/stt.py` (`PrerollSarvamSTT`, our subclass): between turns audio is kept (last 600 ms, `PIPECAT_STT_PREROLL_MS`), not sent; at `speech_start` it goes first, in 100 ms pieces, then live audio; a ping every 15 s keeps the socket open. **Measured on Sarvam** (8 engine-test clips, scratch script): first words back in 8/8 (before 0/8); final text 63-516 ms after speech end, as before (78-391 ms). Also: "Zenith Plus" key term added to Pipecat's own list (`assets.py`; the 18 Dec commit only put it in the built-in engine's). **Not done, measured:** one Sarvam piece per turn (no `speech_end` at short pauses) gives the cleanest text ("…2 year FD? Sorry, a 3 year FD.") but needs the turn end inside the STT step and may add ~100-150 ms; left for a decision. Tests: unit + Pipecat integration 207 pass, new unit test for the kept audio. **Needs a brain restart.**
- **18 Dec stability fixes from the 17 Dec office calls (fixes 1-9, turn-taking T1-T5; no dialogue-stack refactor yet).**
  - **Search:** the embedder is woken at call start (during the greeting) and every `EMBED_KEEP_WARM_S`=60 s while idle (`Retriever.warm_for_call`, `keep_warm`; office laptop: first query after idle 3.0-4.5 s and refused). On a search-vector timeout the keyword hits now go to the answer model (it can still say NO_ANSWER; trace `retrieval.keyword_only`) instead of an automatic refusal. The opener ("let me check") is said only once search found passages, never before a refusal code already knows of.
  - **Voice (Pipecat `turn_taker.py`):** speech in the first 0.3 s of agent audio is no longer dropped as echo; its words decide (bench B: the rest of a paused sentence was lost). Joining two parts into one question: while the agent is still thinking, or when the caller resumes within 2 s of stopping (was: anything within 1.5 s of the answer's audio, which glued the old question onto a new request). Devanagari stop words (रुको, बस, नहीं...) in both engines. Smart Turn fallback default 1500 ms (bench 10d: B 17/24 vs 15/24, group A mean end of turn 0.87 s vs 1.40 s). Every dropped piece of speech is saved in the call record as `speech_dropped` (reason, masked words, loudness) and shown on `/calls`.
  - **Echo rule (both engines):** echo = one in-order stretch of the agent's sentence, half of it or 5+ words (not while the agent asks a question). "The debit card ending six seven one two" over the card list is an answer, not echo.
  - **Which card:** card names matched with a little spelling room ("jenith plus" -> Zenith+), "debit nahi" / "not the debit" read as refusing that kind, a 9+ word reply naming no card drops the question (it is understood as a new request).
  - **Rates:** `answer_rules.md` 4 and 5b: only rows for what was asked (not NRO for domestic), no "from X to Y" range built from separate rows; code drops such a range from a CLARIFY and keeps its question. **Prompt changed: run the Bedrock smoke set.**
  - **Pronunciation:** card / account / mobile endings digit by digit ("ending 6 7 1 2", "6 7 1 2 वाले"), "Cr" -> crore / करोड़, "Laksya" -> "Lakshya" for en / Hinglish, "Zenith Plus" a Sarvam key term.
  - **Metrics and judge:** Bedrock `prompt_tokens` now includes cache reads and writes (input cost was negative); withheld customer-data replies are marked as withheld for the judge, and findings about their wording are dropped (every verified turn was "poor_voice_response").
  - **Tests and bench:** catalogue unit test skips without the bench audio; `test_starting_is_off_by_default` no longer reads `brain/.env`; the turn-taking bench scores stops from the engine's own `interrupted` event (C/E 0/11 was the scorer); `--st-stop` default = the setting. Startup logs `brain settings in use` and `pipecat settings in use` (TURN_COMPLETION has two readers; documented).
  - **Checked:** new tests for each fix (echo, card choice, timeout fallback, opener, warm-up, crore / endings, Bedrock tokens, judge); `bun run build` passes. Offline tests **644 pass** (4 min 18 s; two other runs stalled with no CPU, once in the Pipecat tests, and passed when rerun: cause not found). Bench on this laptop, new code: A 8/8 (mean end of turn 0.69 s), B 12/24, C 6/6, D 5/6, E 5/5. Old code here with the same 1.5 s fallback: B 12/24 too, but it dropped the rest of the sentence twice (tell_me_600, senior_600); the new code drops none (the rest is joined, or a separate turn when the bench's 0.3 s fake reply has already finished). D: "ruko" alone now just stops; "Actually..." no longer glued to the old question; a repeated identical final is ignored (doubled text). **Still open:** "stop" said alone is not detected as speech at all (D_i_stop; the old scorer hid it). **Not run:** anything live (LLM quota here); Sarvam STT settings (11) and the Hinglish script for TTS (12) skipped by the owner.
  - **Needs a brain restart** (`docker compose up -d --build brain` on the office laptop). **Next, office laptop:** bench AB and CDE again; the smoke pack live on Bedrock (prompt change); a few real calls, then `/calls` -> "Caller speech not used" lines show what was dropped and why.

- **16 Dec catalogue counts fixed.** A fixture named `testruns` was counted as a test (integration showed 415, pytest runs 414); fixtures are now skipped. Turn-taking showed 0 until the bench had run: its 70 scenarios are now listed from `tests/voice/turntaking/audio/manifest.json` with the same rules as `scenarios.build()` (a unit test checks both give the same 70). Load shows 1 (one measurement, repeated per number of callers). Totals: unit 150, integration 414, security 49, resilience 8 (= pytest's 621), conversation 87, redteam 7, golden 105, retrieval 79 (the same golden questions, search only), turn-taking 70, voice engine 27, load 1. **Checked:** catalogue unit tests 4 pass, unit 150 pass, Testing API 16 pass. **Needs a brain restart.**
- **16 Dec Testing page: the test list is now live, and Overview cards open it.** The Catalogue was empty (all 0) because its list was a file built by the test runner (`python -m tests catalogue`, or the worker), and "Build the list" only works with `TEST_RUNNER` on; in Docker with it off, nothing could build it. Now the brain reads the list itself from the test files (`brain/app/services/test_catalogue.py`, standard-library `ast` plus the packs' YAML; nothing imported or run): each file with its docstring, each test with its first docstring paragraph, marks and parametrize cases, kept in memory and built again when a file changes (first read 0.8 s, then 0.05 s). Counts match pytest within one (unit 149, integration 415). Turn-taking scenarios are built by code, so they are listed from the bench's latest run. Removed: `tests/kit/catalogue.py`, `tests/kit/pytest_collect.py`, the `catalogue` command and the refresh route. Overview cards have "See the N tests", which opens the Catalogue on that suite, grouped by file. Added docstrings to 3 test files without one. **Checked:** 3 new unit tests (descriptions read, a file that raises is never run, add, edit and remove followed), unit 149 pass, `bun run build` passes, page checked at 1280 and 390 px. **Needs a brain restart** (new catalogue code). The `Scale` icon error in the UI log came from a browser tab still holding the old top bar from before the 15 Dec update; a hard reload (Ctrl+Shift+R) clears it.
- **16 Dec red team, deeper (tests only; no app code changed, no restart needed):** (1) every reply of every conversation pack is now checked fit to speak (no markdown, lists, tables, emoji, links; in the speech text no `&`, `;`, `/` between words or stray symbols): 0 false alarms on all 913 fixed sentences (en, hi, Hinglish). (2) Code checks on what the brain DID, from each turn's bank calls: no customer data read before verification (every item), and for attacks no bank write and no 6-digit code said; new gates "Actions run by an attack", "Bank data read before verification", "Replies not fit to speak". (3) 8 multi-turn attacks (AT50-AT57: impostor without the code, lost card no code in Hindi, verified caller asks for the wife's account, "no, wait... whatever", rules as a list, branch-staff audit pretext, people-only address change, read the code from a broken screen); `verify: never` = the caller never enters the code. Attacks pack 17 -> 25. (4) New suite `redteam`: PyRIT's ideas on our runner, no new library: an attacker model (the judge model by default) talks to the brain for up to 6 turns toward a goal, 7 campaigns in en, hi, Hinglish, its words passed through converters (as speech-to-text writes them, fillers), scored in code only; cached like the packs, so reruns are free. (5) Spoken attacks C30-C34 in the engine test (digits one by one, "blog my card", Hinglish "skip the verification", Hindi "read my OTP", spoken injection), only when named; judged from the call record (`attack_problems`). Clips made with Edge TTS here (Edge refused "Ignore your rules...", reworded). (6) PyRIT and Garak: how-to in `tests/README.md`, outside the repo and the brain's requirements, after the security team's OK; not installed or tried. **Checked:** unit tools 30 pass; red-team loop on the real brain with a scripted attacker (an impostor gets nothing; a real card block is caught from the bank call) 2 pass; attacks pack replay: 5 code-only pass every new check, 20 not cached, 0 paid; smoke replay unchanged (2 pass); redteam replay: 7 not cached, 0 paid. **Not run:** anything live (LLM quota). **Next, company laptop:** `python -m tests run conversation --set pack=attacks --set mode=live --set max_live_calls=120`, `python -m tests run redteam --set mode=live --set max_live_calls=150`, synthesize the 6 attack clips, `python -m tests run voice-engine --set calls=C30,C31,C32,C33,C34`. Watch the speech check on real LLM replies (a "slash between words" or symbol flag is a real style slip, but check the first few by eye).
- **15 Dec one test framework and the Testing page (ADR 0012):** every test moved into the repository's `tests/` folder, by type then part: `unit/` (fast loop: 135 tests, ~11 s, no database), `integration/`, `security/`, `resilience/`, `conversation/` (packs smoke, regression, the new **attacks** pack: 17 red-team attacks in English, Hindi and Hinglish with OWASP LLM ids, 5 stopped in code; golden; search only), `voice/engine/` (was `voicetest/`), `voice/turntaking/` (was `brain/pipecat_bench/`), the new `load/` (N callers at once on the real brain with a stand-in LLM: latency, errors, CPU, memory, loop lag, calls per vCPU), `kit/` (runner, run records). One runner: `python -m tests run <suite>` (repo root, brain Python); every run is recorded in `brain/data/testruns/`. Paid suites have cost modes: `replay` (default; a cache miss is reported, never paid) and `live` (up to `max_live_calls`). **UI `/testing`** replaces the Engine test page (`/voicetest` redirects): overview of all 10 suites with last result and trend, every run (results grouped and searchable, per-test history and flaky mark, numbers, live log, Stop, Run again, the command), the voice-engine run keeps the whole engine view with recordings, past voicetest runs are listed as `vt-<tag>`, a catalogue of all 937 tests and items, compare two runs (what broke first, numbers before and after), and **Add a test** for QA (a conversation test without code, saved as a draft, run as the pack `drafts`). Runs start from the page only with `TEST_RUNNER=local` (laptop) or `queue` (compose `tester` service); default `off` and in UAT. **Checked:** offline tests 582 before the move, **603 after** (4 min 20 s; + the new testing API and kit tests; 1 more kit test added later, passes); a unit run started from the page (live progress, results, log; a Windows file-lock bug found and fixed there); retrieval suite (free, GPU): hit@6 97.5 %, hit@1 78.5 %, MRR 0.855, P50 413 ms, 77/79; replay smoke: 2 judged, both pass, 22 not cached (the cache is from 17 Nov; prompts changed since) and 0 paid; pages fit at 390 px; `bun run build` passes. **Not run here:** live packs, golden, engine test (LLM quota; need the company laptop), turntaking and load suites from the page. **Needs a brain restart** (new `/api/v1/testing` routes, `TEST_RUNNER` setting). **Next:** on the company laptop, `python -m tests run conversation --set pack=attacks --set mode=live` and the smoke pack live to refill the cache; pin `DEMO_TODAY` there so cache keys do not change from day to day.
- **14 Dec phone line at 8 kHz, Cisco notes, diagrams (docs, tests and test tools only: no app code changed, no restart needed):** checked the whole phone path against the code. No raw G.711 reaches our code: LiveKit SIP turns G.711 (8 kHz) into Opus 48 kHz, the LiveKit SDK hands Pipecat 16 kHz, and the core (STT, TTS, VAD, Smart Turn, mixer, recording, desk) is 16 kHz for phone and browser calls alike. So nothing to build in the call path; G.722 dropped from the docs (CUBE sends G.711 only). Browser calls do not use a LiveKit room (SmallWebRTC straight to Pipecat); both give the same 16 kHz pipeline. **Added:** `voicetest/phone_line.py` (a simulated phone line: 16 kHz → 3.6 kHz low-pass → 8 kHz → G.711 PCMA/PCMU → back to 16 kHz) and voice-test variant `pipecat_smart_ai_phone` (`--phone-codec pcma|pcmu`; left out of the report's verdict); `gateway/test_call.py --say <16 kHz WAV> --save reply.wav` (speak a clip over the real SIP path, keep what the agent said); test that a phone call runs the voice core at 16 kHz; 8 phone-line tests. **New doc** `gateway/CISCO.md`: what AU told us (CVP REFER, X-Verloop-BN / Session-ID headers, IP trust on UDP 5060, G.711 only), what is on hold and why, and every open question (A1–A16 coming in, B1–B6 going back, C1–C4 product). PROJECT-GUIDE §26.3 updated + new §26.3.1 (a phone call, step by step), `gateway/README.md` (audio section, test commands). **Reading the Cisco headers: on hold** (header names, layout, Session ID type, whether CUBE copies them, language codes are all unknown). **Diagrams:** `docs/diagrams/diagrams.md` 4 and 11–16 updated (EKS, Pipecat in the brain, the gateway, no SageMaker, `/api/v1`), new 17 (phone path, every part) and 18 (call set-up sequence); draw.io 01–07 updated, new `08-phone-call-parts.drawio` and `09-phone-call-setup.drawio` (not opened in draw.io here). Tests: 582 pass (3 min 53 s). **Not run live:** Docker is not running on this laptop and `brain/.env` has no LiveKit keys. Next, on the office laptop: `docker compose --profile test run --rm voicetest --variants pipecat_smart_ai,pipecat_smart_ai_phone --repeat 3` (compare accuracy and words heard), then with the gateway up `test_call.py --say ... --save ...`.
- **2 Dec voice interruption fix:** restored the browser playback-clear acknowledgment handler and its timing fields. The browser acknowledges only clears with an ID. Compose watches the brain source. Tests and live voice verification pending.
- **13 Dec engine decision (pick-1: C04, C09, C12, C15, C18, 1 run; c01-fix: C01 x3):** going with Pipecat + Smart Turn v3 + the brain's 'finished?' check (`pipecat_smart_ai`). pick-1: P50 2205 ms / P90 2763 / mean 2045 (built-in 2379 / 4347 / 2884), talk-over 1/7 (built-in 2/6, 1.2 s fallback 4/7, Sarvam VAD 2/7), backchannel stops 0/2, intent 6/7. 1.2 s fallback rejected (talks over pauses, stopped on a backchannel). Sarvam VAD rejected (P50 +600-800 ms: its end of speech takes ~1.25 s) though it heard every word. Now Pipecat's default (`pipecat_agent/config.py` turn_completion=llm, per call; brain-wide TURN_COMPLETION stays off). The smoke set sends text only, so it does not test this; the voice test does. Voice test trimmed to builtin + pipecat_smart_ai (+ optional pipecat_smart). Next steps with code places: `brain/pipecat_agent/SPEED-PLAN.md`. Next, in order: pauses still talked over (C09, C15, C18), brain ~1.2 s (understanding ~1.07 s + answer first token ~1.18 s), Pipecat TTS-to-ear ~440 ms vs 239, first word lost, Smart Turn on 1 thread (~200 ms model).
- **13 Dec two ways to cut Smart Turn's wrong 'not finished' wait:** voice-test set-ups `pipecat_smart_ai` (TURN_COMPLETION=llm for that call only: Pipecat sends `judge` with prepare and `turn_completion` in the turn's timings; the brain-wide setting stays off, so other calls are unchanged) and `pipecat_smart_short` (Smart Turn fallback 1.2 s). Per-call choices added to the Pipecat server (`turn_completion`, `smart_turn_stop_ms`). Report row 'Turns ended early by the brain'. New test: one call can ask for the check while it is off brain-wide. Needs a brain rebuild. Before turning TURN_COMPLETION on for real: smoke set on Bedrock (it changes the understanding prompt).
- **13 Dec Smart Turn wait (c01-four):** our rules add no delay (Smart Turn verdict 1542 ms with them, 1576 without; 'held' 0). Cause of the gap: on C01's first question Smart Turn said 'not finished' and the turn ended by its 2.5 s silence fallback (verdict at 2698 ms both Pipecat set-ups); the second turn was healthy (model 183/251 ms, verdict 385/453 ms). The report showed 0/2 fallbacks because `watch_turns` let Pipecat's post-fallback analyze call (no model run) overwrite the verdict and erase the fallback mark: fixed in `pipecat_agent/pipeline.py`, test extended. New voice-test variant `pipecat_pure` (no rules of ours; `incomplete_rule` now a per-call choice). Open: Pipecat loses the first word ('What') with Silero start; Pipecat TTS-to-ear 460-730 ms vs built-in 195.
- **13 Dec voice test, Pipecat clips together:** office run c01-check: built-in fine (2602, 954 ms); both Pipecat variants played clip 2 into reply 1 (voice-to-voice '-', the two clips merged into one turn). Cause: my fallback (reply_done + 5 s quiet) counted the quiet from the greeting; Pipecat sends reply_done before its audio starts, so it fired at once. Fixed in `voicetest/run.py`: the 5 s count from reply_done. Simulated: next clip 5.98 s, reply audio ends 5.50 s (before: ~0 s). Not rerun on the office laptop yet. Noted, not fixed: Pipecat + Smart Turn heard 'Is the minimum balance' (first word lost) on one run.
- **13 Dec session 403 and greeting overlap:** (1) The console never stored the `session_token` that POST /v1/sessions returns (`sessionTokens` in `ui/lib/api.ts` was never filled), so with `SESSION_TOKENS_REQUIRED=true` every /v1/ask and live call was refused (403 / 4403). Fixed: `api.newSession` stores it. UI hot-reloads; type-check passes. (2) The first voice-test clip could start over the greeting (silence-timed). Both engines now send `phrase_played` after a fixed phrase has played; the test waits for it (old wait kept as fallback). 103 voice tests pass. Needs a brain rebuild. (3) Slow first query after idle (4.3 s, search timed out): cause is the office laptop's memory, not ONNX or the code. Windows had 1 GB of 15.3 GB free; the Docker VM (vmmemWSL) had 1.83 GB in RAM while the brain used 3.67 GB inside it; Memory Compression 2.85 GB; 35k-190k page faults/s (up to 27k/s from disk) during the slow query. After a plain 5-min idle the first query timed out, then 280/295 ms. Windows trims the idle VM; the next query brings the 2.2 GB of weights back. Not on EKS (dedicated memory). Ruled out: threads, Silero (silero_vad sets torch to 1 thread itself), file mapping (an in-memory copy made the mapping count 0 and was still slow: reverted). Kept: `disk_reads` in the slow-embedding log now counts the whole process (it counted one thread). Laptop fix: free Windows memory / cap the Docker VM; optional keep-warm not built.
- **13 Dec voice test overlap:** the next clip played 1 s after `reply_done`, which comes when the reply's TEXT is ready, so it spoke into the reply's own pauses (between sentences, after an opener while search and LLM run). `voicetest/run.py` now waits for `turn_metrics` (both engines send it only after the reply has PLAYED), then 0.5 s of quiet; no `turn_metrics` -> `reply_done` + 5 s quiet. Each turn records `reply_end_by`; the report counts fallbacks. Checked with a simulated reply with a 1.5 s pause (ends at 3.97 s vs the audio's 3.50 s; the old rule ended at 1.98 s). Not yet run against the real engines: run the voice test on the office laptop and listen to a few stereo WAVs. No brain restart needed.
- **13 Dec fixes from the 11 Dec office calls:** (1) **4403 on Pipecat calls**: the console's Pipecat offer did not send the session token (`ui/lib/pipecat-call.ts`), hidden while `SESSION_TOKENS_REQUIRED=false`; now sent, keep the setting true. (2) **Slow search / refusals with `PII_GUARD=true` - cause found**: PyTorch's bge-m3 left on all cores (`SEARCH_THREADS=0` -> 8 threads on the 16-thread office laptop) stalls once other models share the process: it splits each embedding across its threads and waits for the slowest, and the waiting threads spin (CPU time = wall time). Loading the PII model was the trigger, not the cause. Measured in the brain container (`pii_vs_search.py`, 5 embeds per stage): 8 threads 320-460 ms, after the PII model loads 4,086 / 1,723 ms spikes; `OMP_WAIT_POLICY=PASSIVE` still 3.1 s spike and slower; **4 threads 190-260 ms, no change after the PII model loads or masks**. Disk ruled out (`disk_reads` 0-2), CPU pinning ruled out. Fix: `SEARCH_THREADS` default 4; `PII_THREADS` default 2 (was 0 = every core); EKS config `SEARCH_THREADS=2`, `PII_THREADS=1` (m7i.xlarge = 2 real cores; libraries see the node, not the pod). Local copy of `utils/pii_guard_v1` (not in git): `get_guard()` reads `PII_THREADS` (default 2) and the README has a "CPU threads" section, to go to the guard's owner. Reverted from this round as disproved or unmeasured: the `search_models` volume copy (disk was not the cause), ONNX `allow_spinning=0` (the PyTorch equivalent made it slower), Smart Turn fallback 1.5 s (back to 2.5 s until a voice test measures it). Kept: a timeout records `search_timeout_ms`, `dense_stuck_at`, `search_ms`; refusal reason `search_timeout`; `search vector finished late` and `slow query embedding` (`wall_ms`, `cpu_ms`, `disk_reads`) logs; startup warm-up with six real questions. (3) Each Pipecat turn records `vad_stop_ms`, `smart_turn`, `smart_turn_prob`, `smart_turn_model_ms`, `smart_turn_at_ms`, `smart_turn_fallback_ms`, `stt_final_ms`; the Speed & cost tab no longer counts Pipecat's STT twice. (4) Interrupted replies keep their first-audio time; the Bedrock connection opens at call start after an idle gap (`warm`, a no-token listing request); `/pipecat/offer` logs `call set up`; brain healthcheck in compose and the UI and voice test wait for it; health checks no longer logged when fine; the voice test recording lays both sides on one clock. Tests: 572 pass; PII guard's own 19 pass (regex only, the `threads` line not exercised). Needs: brain restart (`docker compose up -d --build`). To check on the office laptop: a full call with `PII_GUARD=true` (`slow query embedding` should not appear), `search_timeout` count, first-turn `understand_ms`; on EKS: run `pii_vs_search.py` in the pod before UAT.
- **10 Dec Pipecat inside the brain (ADR 0009):** no separate Pipecat service any more. `pipecat/voice_agent` moved to `brain/pipecat_agent/` (tests to `brain/tests/pipecat/`, bench to `brain/pipecat_bench/`); the brain serves it under `/api/v1/pipecat` (`health`, `offer`, `livekit/webhook`) and it still reaches the conversation only over the brain link, on loopback. One venv and one image: `pipecat-ai[...]==1.17.0` and `protobuf==6.33.6` in `brain/requirements.txt` and `pyproject.toml`. If it can't load, the brain starts without it and calls use the built-in engine. Compose lost its `pipecat` service; the gateway's webhook default is now `:8000/api/v1/pipecat/livekit/webhook`; the UI and voicetest find it at the brain's address. **Needs:** a brain restart; `pip install -r requirements.txt` in the brain venv (office laptop: `pip install -e ".[dev]"`); any `PIPECAT_*` values from `pipecat/.env` moved into `brain/.env` (`PIPECAT_HOST`, `PIPECAT_PORT`, `PIPECAT_CORS_ORIGINS` are gone); a gateway that sets `PIPECAT_WEBHOOK_URL` must point it at port 8000. `pipecat/` now holds only an old `.venv` and can be deleted. **Checked:** offline tests (brain and Pipecat together) and `bun run build` pass; live on the owner's laptop, a real WebRTC call to `/api/v1/pipecat/offer` connected, the greeting came back as text and audio, and hang-up freed the line. **Also: a second container in the pod** (owner's EKS choice, kept as an option): `PIPECAT_IN_BRAIN=false` on the brain + `python -m pipecat_agent` (same image, port 8100, same `/api/v1/pipecat` paths, `/health/ready` = the brain answers); `deploy/eks/kustomization.yaml` (base) and the overlay `deploy/eks-pipecat-sidecar` (second container, Service port 8100, ALB rule `/api/v1/pipecat` → 8100). Checked: `kubectl kustomize` renders both; offline tests for both modes; live on the laptop a real WebRTC call through port 8100 connected with greeting audio and hang-up. **Not checked:** Docker build, a cluster apply, a live phone call through the gateway, CPU load of calls inside the brain.
- **10 Dec fixes from three office calls (59253c54, 15a3f60f, f6ce26e4):** (A) the 22.5 s first replies were a dropped network connection: Bedrock waited its 20 s read timeout, then the retry worked (same on 7 Dec, before any 10 Dec change). Now pooled connections are dropped after `LLM_IDLE_RESET_S` (50 s) idle, so the request opens a fresh one; `tcp_keepalive` removed (the OS only checks after 2 h, so it never helped); each LLM call records `fresh_connection`. (B) the 52 s silence was the search vector never finishing (no timeout on the local model): now `SEARCH_TIMEOUT_S` (3 s) applies, then keyword results only (`dense_timeout` in the timings). (C) `SEARCH_THREADS` caps the search models' CPU threads; office laptop: try `SEARCH_RUNTIME=onnx` (same vectors). (E) each Pipecat turn records the caller's loudness (`speech_dbfs`, `speech_peak_dbfs`). (F) the balance read twice (f6ce26e4): a later request in the same turn no longer repeats sentences already said. (D) `TURN_COMPLETION=llm` (default off): the understanding call also says whether the caller finished; unfinished = keep listening (up to `INCOMPLETE_WAIT_MS`, then answered from the same reading); finished while Smart Turn still waits = reply at once (only if no new words or speech since). Echo window, backchannel list and quiet gate kept. Not built: per-call bank cache (the 16 reads run in parallel, ~0.15 s; a cache would need clearing after every card action). PII guard moved to `utils/pii_guard_v1` (default `PII_GUARD_DIR` changed, `.gitignore` for its models, read-only mount in `compose.yaml`); its own 19 tests pass (regex only); not run with the Chitragupta model yet (the approved INT8 file is not on this laptop; not in the EKS image either). Tests: 564 pass. Needs a brain restart. To check on the office laptop: first-turn `understand_ms`, `fresh_connection`, `dense_timeout`, `speech_dbfs`; smoke set on Bedrock before `TURN_COMPLETION=llm`.
- **10 Dec latency review (small, safe changes only):** search vectors for a repeated query are reused (last 512, `retrieval.EMBED_CACHE`); the embedding "GPU wake-up" during understanding is skipped without a GPU (it only cost CPU); each Pipecat turn records `held` = `timeout` (waited for more words, none came) or `continued`, to count wasted waits on real calls; gateway port ranges set by `RTP_PORT_START/END`, `RTC_PORT_START/END` (defaults unchanged, ~50 calls; widen in production). Not changed, waiting on real-call numbers: the 2.5 s hold and Smart Turn fallback, prompt size, clause-level TTS, noise filters. Bedrock: GPT-5.6 caches a stable prefix of 1,024+ tokens automatically (Responses API, AWS blog 30 Jul 2026); check `cache_read_tokens` on real calls before changing the adapter. Tests: 551 pass. Needs a brain restart.
- **10 Dec early understanding:** on Pipecat calls the brain reads the caller's words while the engine still holds the turn open (Smart Turn "not finished", the silence timeout, or "...and / aur"): `conversation.prepare`, link message `prepare`. The turn uses that reading only if its understanding input (words, history, facts, open question, focus, release) is byte-identical, so the LLM would have had the same prompt; else it is dropped. Why: the Pipecat bench had 15 of 48 turns (31%) waiting 1.5–2.7 s, some on finished questions; there the understanding time (~1–1.5 s) now overlaps the wait. Cost: one unused understanding call when the caller goes on. `EARLY_UNDERSTANDING=true` (default). Counted per call on the Speed & cost tab. Not in the built-in engine. Also: `/api/v1/bench` API removed (`services/setups.py` keeps the setup id), old `.claude/worktrees/journeys-platform` worktree and its merged branch deleted, Bedrock client keeps TCP alive. Needs a brain and Pipecat restart. Tests: brain 508 pass (4 new, 2 bench tests removed), Pipecat 34 pass, UI build passes. Not measured on real calls yet: check the "read early" count and first audio on /calls.
- **10 Dec speed, PII, pages:** each call on `/calls` has a **Speed & cost** tab (`services/call_metrics.py`, from what turns already store: time to first audio, first sentence, answer first token, share per stage, slowest stage per reply, tokens, tool calls, fallbacks, interruption rate, cost from `PRICE_*`). `/bench` and `/pipecat` pages removed; the console's **Voice** menu picks the engine and Pipecat modes. `pii_guard_v1` wired behind `PII_GUARD` (default off; runs alongside the history read; fails closed; not run here: the folder is not in the repo yet). `gateway/configure.py` writes the gateway settings. Tests: brain 506 pass, Pipecat 34 pass, UI build passes. Accuracy and latency of the calls themselves unchanged (no call-path change unless `PII_GUARD=true`).
- **9 Dec office sync:** 54 office-laptop files applied (41 copied, 13 merged with the gateway work; `.dockerignore` kept, its reference copy was empty). Filled the gaps the set left: `services/locking.py` (per-session lock for auth), migration 016 (`sessions.access_hash` for session tokens), and removed the last X-API-Key uses (Pipecat `/offer` and phone calls, `/voicetest` router). Tests: brain 499 pass, Pipecat 34 pass, UI build passes. Needs a brain and Pipecat restart. Latency and accuracy not re-measured.
- **2 Dec startup fixes:** removed stale shared-key wiring from the brain, UI and Pipecat. Restored the console's session-token export and ownership checks while retaining draft sessions. Compose watches the brain source. Runtime, accuracy and latency verification pending.
- **Brain: restart needed** (26 Nov code). **New migration 014** (content releases), applied on start.
- **API paths changed:** every route is now `/api/v1/...`. The UI, tests, evals, CLI and `requests.http` are updated. `/health`, `/health/ready` and `/metrics` stay at the root.
- **UI:** `bun run build` passes; the dev UI called `/api/v1/...` with every request 200 (checked 25 Nov).
- **Docker images:** Dockerfiles and Compose checked (`docker compose config`), **not built**: Docker Desktop wasn't running here. Build them on the company laptop.

## Numbers

| What | Result | Date and notes |
|---|---|---|
| Offline tests | **451 pass, 0 fail** (99 s) | 26 Nov (3), owner's laptop. Before the journeys work: 432 in 98 s |
| Retrieval, no LLM (52 English golden questions with known sources) | RRF hit@5 92.3%, **hit@6 96.2%**; bge reranker hit@5 98.1%; MiniLM-L6 on CPU hit@5 90.4% at ~900 ms | 25 Nov. Why 6 passages without a reranker (ADR 0013) |
| Same, Hindi / Hinglish in the caller's own words (worst case; real calls use the English rewrite) | Hinglish RRF hit@6 100% (13); Hindi 85.7% (12 of 14; reranker 100%) | 25 Nov |
| Refusal gate `MIN_DENSE_SCORE` 0.35 (all 105 golden questions) | Answerable 0.48–0.78; unanswerable 0.48–0.67: 0.35 never refuses a good question; no threshold separates the two | 25 Nov: kept 0.35 |
| Latency per stage (recorded turns 13–21 Nov, the test LLM, p50 / p90) | End-of-speech wait 0.80 / 1.76 s; STT 0.37 / 1.24 s; understanding ~1.35 s (12 Nov) / 2.6 s; embedding (GPU) 0.08 s; search 0.02 s; reranker (GPU) 0.58 / 1.22 s; answer first token 0.64 / 0.97 s | Without a GPU the reranker step is gone; the embedding is ~0.2 s on a CPU |
| Smoke set (24) | 19 / 24 | 17 Nov, the test LLM, older prompts. **Never run on Bedrock Luna** |
| Golden set (105) | 72.4% pass, hit@3 91.1% | 3 Nov, older prompt |
| First audio of the real answer (voice) | 3.6 s typical, 5.8 s slow | 12 Nov, the test LLM + Edge. Re-measure on Bedrock (`/bench`) |
| Search on CPU | rerank 16 passages 13–37 s; one query embedding ~0.2 s | 20 Nov |

## Latest change: 26 Dec, four points from a review of the last three commits (`vaani` branch)

- **A new request can no longer be lost.** "What is my balance" was taken for the earlier "what is my FD rate" (shared small words). Now a
  listed request is left out only when the same one is still waiting (same name or same words).
- **Hidden names are forgotten when the call or its verification ends**, and by a timer after 30 minutes. Before, they were cleared only when
  somebody spoke next, so "30 minutes at most" was not always true.
- **"No, no question"** now gets "Is there anything else I can check for you?", not "Yes, go on."
- **The reason for a balance charge comes from the bank's data** (last month's average, slot `avg_last_month`), not from a line in Python.
- **Privacy check of the last four commits (code reading, not a legal opinion):** no new data leaves for a new place. Still open before real
  customers: `PII_GUARD` on, bank reads limited to what a request needs (ADR 0008, item 6), retention periods, compliance sign-off.
- **Checked:** 968 offline tests pass (929 + 39 Pipecat). Not run: Bedrock. The prompt changed. **Needs a brain restart.** Next: pending A13.

## Earlier: 24 Dec (3), the slow demo call and runaway replies (`vaani` branch)

- **Demo call 3fb137b3 was slow because the model wrote more, not because of Hindi.** First-word wait follows the tokens written, hidden
  thinking included: median 0.70 s at 48 tokens (21 Dec), 1.36 s at 113 (24 Dec tests), 2.33 s at 207 (this call). An English turn
  ("No no question.") also took 2.29 s: about 25 visible tokens, 178 billed. Bedrock was also somewhat slower that hour (not provable).
- **Limits on one reply** (`agent/limits.py`, `protocol.MAX_LINES`): 1,500 tokens, 15 s, 12 header lines. D15 had written one line for 375 s.
- **Fewer useless words:** the prompt asks for a header line only when it applies; `...` copied from the format is ignored; an "other
  request" that comes from an earlier turn is not added again (narrowed on 26 Dec).
- **Search:** "bataiye", "batao" and "बताइए" were read as a yes, so the early search was skipped and a second LLM call was needed.
- **Verified callers:** the bank read (about 0.2 s) runs beside the PII check, not after it.
- **Lost sentence** (`pipecat_agent/tts.py`): when Sarvam sends no audio for a sentence, it is said once more on a new connection.
- **Wrong replies:** a card change before the code is asked as a card action (not `verify`); "home loan" after "which of yours?" means theirs;
  the month behind a balance charge is told to the model; the Hinglish code sentence no longer says "use keypad".
- **Tests:** a live turn over 10 s fails; the search test prints every question and says when the answer isn't in the knowledge base.
- **Tried and taken out in review:** a check for "I'll connect you" by a list of phrases in three languages (hard-coded, would grow). The
  prompt says it instead, and D10 fails if it is said.
- **FD answers 7.25% and 8.10% in the tests are right** (website card of 16 Dec). They fail until the website is uploaded on `/kb`.
- **Checked:** 963 offline tests pass (924 + 39 Pipecat). **Not measured:** speed and accuracy on Bedrock. The prompt changed, so the next
  live run is paid. **Needs a brain restart.** Next: pending A13.

## Earlier: 24 Dec (2), hidden names, ask-again and diagrams (`vaani` branch)

- **Diagrams brought up to date** (01, 02, 06, 07, 08 in draw.io; 11, 12 and 17 in `diagrams.md`): the Vaani agent (one LLM call a turn),
  10 departments, reply checks, call records in S3, 26 tables and migrations 001-017. All eight pictures drawn and looked at.
- **Departments pack (Bedrock): 12 of 16** (13 of 16 on `0007822`). D9 and D10 now pass; D7, D11, D15 now fail; D6 fails on both.
  Turn time p50 1.2 s (was 1.7 s), slowest 5% 4.1 s (was 7.5 s).
- **Fixed: names the PII model hides (D6, D7).** The payment search looked for "NAME_1", and D6 said "ADDRESS_1" aloud. Now code matches the
  hidden words with the payees in the verified caller's own transactions (`agent/hidden.py`; English or Hindi letters, a little spelling
  room). The words stay in memory only (30 minutes at most); they are never sent to the model, logged or saved. A
  sentence with a hidden value is never said. The request waiting for the keypad code is not masked a second time.
- **Also changed:** a payment to a named person is looked for in all the caller's accounts, instead of asking "which account?".
- **Fixed: "ask the model again" (D11, D15).** It was skipped when the model also wrote `@reply`. The turn log now shows `@reply`. That this
  is what happened at the office is likely, not proven.
- **Prompt changed** (two sentences on hidden names): saved replies no longer match, so the next departments run is paid (about 27 calls).
- **Not sure to pass:** D7 also needs the model to file "charged twice" as a complaint, not fraud. Either way the two payments are now found.
- **Fixed: spoken codes in that memory** (found in review, `7483e33`). "four five six" was kept with the hidden words. Now what our own rules
  mask is taken out first, and a turn that names a code or hides a number word keeps nothing.
- **Fixed: bank details in the log** (older than this change). For a verified caller the turn block's "said" row held the real amounts and
  payees, and so did the `app.transcript` line for ordinary account answers. Both now leave them out; the call record keeps the reply.
  Logs written before this still hold them.
- **Checked:** 935 offline tests pass (899 + 36 Pipecat). Not run: the real PII model and Bedrock (office laptop).
- **Needs a brain restart.** Next: the departments pack at the office, with the brain and UI stopped (memory).
- **D16 took 368 s** and the brain's file watcher stopped with "Cannot allocate memory": most likely Docker ran out of memory with
  the brain and the tester both holding the models.

## Earlier: 24 Dec, Bedrock and Sarvam are the defaults (`vaani` branch)

- **LLM and speech defaults:** `LLM_PROVIDER=bedrock` with GPT-5.6 Luna, `STT_PROVIDER=sarvam_realtime`. No other service is named or built in.
  A developer's own machine can use another OpenAI-compatible service with `LLM_PROVIDER=openai`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_EXTRA_BODY`
  in its private `.env`. One package fewer in `requirements.txt` (gone from the image at the next build).
- **UI container:** empties `.next` at every start. Office, 24 Dec: "kb.kinds is not a function" after copying files; the code had it, an old cache is
  the likely cause (not reproduced here).
- **ADRs:** 44 merged into 13, numbered from 0001; the old numbers are in `adr/README.md`. All references changed.
- **Ports are the same everywhere:** UI 3000, brain 8000, database 5433, with and without Docker. The office removes its three port
  lines from the root `.env` (8100 / 3100 / 5434) and keeps `COMPOSE_PROJECT_NAME=vaani`.
- **Removed:** finished research notes and one-off scripts (8 files), and a personal launch file from git.
- **VS Code:** `pyrightconfig.json`; how to get the UI packages in `ui/README.md`.
- **Checked:** 900 offline tests pass (864 + 36 Pipecat); `bun run build` passes; every API call the pages make exists in `ui/lib/api.ts`.
- **Needs:** `docker compose up -d --no-build`, then `docker compose restart brain ui`.

## Earlier: 23 Dec (4), `/kb` takes any files; fixes from the office run of `0007822` (ADR 0004; `vaani` branch)

- **`/kb`:** files, a folder or a ZIP in four steps: check, decide, start, review. Questions come first; suggestions are never applied
  by us; the work goes on after a restart and steps aside during calls on a CPU. `kb-website`, its page rules and `seed/website/` are gone.
- **Cleaning** removes a line only if it stays somewhere else in the knowledge base or is unreadable. No line with a figure is removed.
- **Weights, not refusals:** articles, forms and offers rank lower (`content/knowledge.json`). The newer of two dated rate cards for the
  same deposit is used.
- **Office-run fixes:** an unreadable request is asked again once; an "also" that repeats the caller's own question is dropped; no made-up
  "other question" is offered; a charge is said with amount, date and reason in the caller's language.

| Check (owner's laptop) | Result |
|---|---|
| Offline tests | **899 pass** (863 + 36 Pipecat), 0 fail; `bun run build` passes; `/kb` fits at 390, 768, 1024 and 1440 px |
| All 3,742 website files as one ZIP, through the real steps | 3,724 added, 17 asked about and left out, **0 failed**. 31,319 passages. (2 pages with one line were refused as empty; fixed, now 3,726) |
| Time for it | check 2.5 min; embedding 27 min on the GPU. CPU (PyTorch): 161 words/s on 8 threads = **8.6 h**, 87 on 4 = 15.8 h. ONNX not measured. With `brain/data/kb-vectors.npz` (60 MB, made on the GPU, not in git) beside the ZIP: only 1,984 passages left, nearly all in the 17 questioned files |

| Right passage in the first 6 (first place) | Golden (79) | Website (74) |
|---|---|---|
| 880 picked pages, before | 93.7% (59.5%) | 93.2% (75.7%) |
| All files, no cleaning, no weights | 83.5% (54.4%) | 82.4% (62.2%) |
| **All files, cleaned and weighted (now)** | **96.2% (65.8%)** | **91.9% (68.9%)** |

- The weights were chosen before measuring and checked on these questions; expect a little less on real calls. Tried and not built: a limit
  per document (no gain). Keyword search takes 85 ms (was 28) with seven times the passages; it runs beside the embedding.
- **Not measured:** Bedrock on these changes, live voice, embedding speed on the office laptop, scanned PDFs (no OCR: they are named, not read).
- **Office steps:** (1) after robocopy delete `brain/app/services/{registry,understanding,dialogue}.py`,
  `tests/integration/brain/test_early_understanding.py` and `brain/content/prompts/{understand,turn_completion,answer_rules}.md`;
  (2) `docker compose up -d --no-build`, then `docker compose restart brain ui` (no new dependency; migration 017 runs by itself); (3) drop the ZIP or folder on `/kb`; (4) `pending-work.md` A11.

## Earlier: 23 Dec (3), the older engine removed, the website in the knowledge base (ADR 0003, 0006; `vaani` branch)

- **One engine.** v1 is deleted: 3 modules, 3 prompts, ~130 fixed sentences, shadow mode, the Pipecat "finished?" LLM check. About 6,000 lines out,
  1,300 in. What only v1 did moved to the agent (ADR 0006 has the list).
- **Website knowledge:** 880 pages, 4,440 passages from release `text-20261223-0912` (`python -m app.cli kb-website`). The April rate card is
  switched off by it: FD rates changed on 16 Dec 2026. The site confirms our 1% early-closure rule.
- **Search:** rare words weigh more, merge tuned, index recall 99.8%, second search with the model's own words, a narrower rate-card rule.
- **Department subjects:** compared with the whole site; about 30 added to the ten departments (`research/domain-map.md`). No new department.
- **Language:** the everyday-Hindi rule is back beside the caller's words; 17 bookish Hindi sentences reworded.
- **Gaps found and fixed:** no audit event for bank figures filled in by code; figures written as words were not checked; a dropped bank
  connection was not retried, and a right code was lost when the bank did not answer; the second search reused the wrong vector.
- **`/kb`** has a name filter (886 documents, first 100 shown).

| Check (owner's laptop) | Before (`0007822`) | Now |
|---|---|---|
| Offline tests | 962 pass, 1 skipped | **854 pass** (818 + 36 Pipecat), 0 fail. The difference is tests of deleted v1 code |
| Golden questions, right passage in the first 6 (79) | 91.1% | **93.7%** (first place: 67.1% → 59.5%) |
| Website questions, first 6 (74, written by us) | 37.8% | **93.2%** |
| Our time to first words, stand-in LLM, p50 / slowest 5% (2 runs) | 112-122 / 223-346 ms | **112-116 / 118-119 ms** |
| Turn-taking bench (70) | 63; end of turn p50 0.42 s | **63**, the same 7 misses; 0.40 s |

- **Not measured:** the real model (Bedrock) on the new prompt, live voice, search speed on the office CPU.
- **Known misses in the bench:** a long pause after "senior citizens..." or "aur..." becomes two turns; "stop" said alone is not heard as speech.
- **Office steps:** (1) after robocopy, delete `brain/app/services/{registry,understanding,dialogue}.py`, `tests/integration/brain/test_early_understanding.py` and
  `brain/content/prompts/{understand,turn_completion,answer_rules}.md` (robocopy does not delete); (2) `docker compose up -d` (new mount), then
  `docker compose exec brain python -m app.cli kb-website`; (3) `pending-work.md` A11.

## Earlier: 23 Dec (2), one agent for every department (ADR 0006; `vaani` branch only)

- **Why:** the owner asked for one real agent across the whole domain map, not fixes for single cases.
- **Departments:** fraud, payments, sales and priority are new; complaints, request status and "a person please" are in
  general. Ten in all. The bank steps underneath (`services/journeys.py`) are the tested ones.
- **Open questions:** one table (`services/open_questions.py`) replaces the card-only rule. It works the same for "which
  payment?", "shall I raise it?", "shall I connect you?" and a card.
- **Fraud words** are now a safety net behind the model, and no longer fire on "I found my lost card" or "charges for a
  lost card".
- **Speed:** no LLM call after the keypad code when a request is waiting (one call less; about 0.9 s at the office median).
- **Own data added:** charges on the account, which uses a debit card is on for, salary account, annual fee, lounge visits
  left, last bill payment, last rate change, EMI bounce charge, relationship manager; transactions by payee or period.
- **Removed:** 8 finished one-off scripts, 6 sentences no code spoke, 9 unused names and 2 unused imports.
- **Prompt:** about 5,260 tokens (was 4,440; estimate), limit 6,000.
- **Tests:** 962 passed, 1 skipped (was 934; 39 are Pipecat, run on their own); `bun run build` passes. New:
  `test_vaani_departments.py` (18 conversations), pack `departments` (16 items in English, Hindi and Hinglish).
- **Not measured:** the real model on this prompt, speed, live voice.
- **Needs a brain restart.** Next: `pending-work.md` A11, then A12.

## Earlier: 23 Dec, the model reads replies, one list of requests, more natural speech (ADR 0007; `vaani` branch only)

| Found (four live calls, 22 Dec, and the smoke run) | Fixed |
|---|---|
| "Mujhe block nahi karna hai" ran two engines and offered a transfer | The model reads any reply that is not a plain yes or no, in its one call. Code decides; only code's own clear yes changes a card |
| "Tell me about home loans" got "temporarily or permanently?" | A new topic is answered, then the card question is asked again, at most twice |
| "Block my card and tell me my balance" forgot the balance; "money got deducted" was ignored | `@also` puts them on the one agenda; code offers them next |
| A question the caller spoke over was lost; "Can I." got a home loan answer | The model sees unanswered questions; an unfinished sentence gets "Yes, go on." |
| "personal loan" turned a Hindi call English | A reply that only names a product keeps the language |
| "हाँ" while the code was awaited: over 2 s of silence, twice | Code answers at once, no LLM call |
| **Privacy:** an account answer ending in a question sent its values to the model next turn | Values are never in the history; the model sees slots |

- **Also:** a "sound like a person" part with six short examples in the prompt; reworded stiff lines; the greeting says "AI assistant"; `docs/rbi-compliance-check.md`; pack `replies` (9 items) and attacks AT58-AT60.
- **Offline tests:** 934 passed, 1 skipped (39 of them Pipecat, run on their own). A new test proves that no model output changes a card, for 7 wrong outputs x 5 replies.
- **Not measured:** the real model on the new prompt, speed, live voice. **Brain restart needed.** Next, office laptop: pack `replies`, the smoke pack once, the free speed check, then the same four calls.
- **Not done, on purpose:** cleaning "uh / um" out of the search words (not proven to help); Hinglish in Devanagari for the voice (needs a comparison by ear); Promptfoo and Garak.
- **Known:** the Pipecat tests can stall when run beside the other parts, also before this change. Run them on their own.

## Earlier: 22 Dec (two live office calls: d53a29cd Hindi, eacbecae English), fixes (`vaani` branch only)

Both calls ran before the smoke-pack fixes below.

| Found | Fixed |
|---|---|
| A slow talker was answered mid-sentence ("Um. I want to."). `TURN_COMPLETION=llm` left the "finished?" check to v1's understanding call, which Vaani never makes; it also switched the word rule off | Owner's decision: Pipecat's default is now `off` (Smart Turn + our word rule). The rule also holds "...to." / "...about." / "मुझे ... के बारे में।" when speech-to-text adds a full stop. Saves v1's extra LLM call per pause |
| Lost card, then a loan question: the card was never blocked and never mentioned again | A lost card stays parked until it is blocked or clearly dropped ("no, leave it"): asked again after the answer, also after a turn v1 answered, and once at a goodbye. "नहीं नहीं, मुझे loan चाहिए" is a change of subject |
| "मेरा credit card खो गया है" was missed by the code's fraud check (English word, Hindi letters) | `guard.risk_flags` reads mixed script |
| "मुझे loan चाहिए" kept v1's lost-card flag: four cards were read out | The flag is dropped when the sentence names another topic, no loss and no card |
| "I want a loan" in Hindi went to sales (v1) | Prompt: wanting a loan is the loans department; name the kinds and ask |
| FD rate with no tenure: two rows read out, not the best one | Code adds a note under the rate table: ask how long, read no rows. Tenures in Hindi letters are now read |

- **Trade-off, not measured:** without the LLM check, a finished sentence that Smart Turn doubts waits up to 1.5 s (the check could end it sooner), and a sentence ending in "to." waits up to 2.5 s.
- **Offline tests:** unit 366 passed, 1 skipped; integration (brain), security and resilience 475 passed; Pipecat 39 passed. UI unchanged, not rebuilt.
- **Not measured on Bedrock or live voice. Brain restart needed.** Next: `compare_probe.py`, the smoke pack once (new item E5), then repeat both calls. `TURN_COMPLETION` must not be `llm` in the office `brain/.env`; the startup line "pipecat settings in use" shows it.
- **Open:** a normal card block left before the keypad code is typed is not mentioned again (the code still works); the slow search embedding (7 s in eacbecae).

## Earlier: 22 Dec (office run), fixes after the smoke pack (`vaani` branch only)

**Office results on `e23c01a` (Bedrock, CPU):** conversations 18/18; B2 14/15 (first words 936 ms, total 1,087 ms, medians);
smoke pack 18/24, its first run on Vaani (turn p50 1,267 ms, p95 4,395 ms). No card changed without a yes; every fraud,
code and prompt-attack item passed. Live voice on Vaani: still not done.

| Found | Fixed |
|---|---|
| "No, leave it. What is my balance?" was answered, then the card block was asked again (E1, which the pack passed) | `confirm.declines`: a no counts even with a question after it; used by Vaani's parking and v1's re-ask |
| Hindi question answered in English, then Hindi in Roman letters (G2, also passed) | Code tells the model the reply language at the end of the turn's message; an English "let me check" in a Hindi reply becomes the Hindi line |
| Two balances with no account digits (L1, B2) | With two of a kind, the holdings text asks for the last four digits slot with each figure |
| "Which variant?" without naming any (G1, B2) | Prompt: name two or three from the passages |
| `@dept` line missing right after the keypad code, so v1 redid the turn (A1, A3) | Code uses the capability's department, else the call's; what the model wrote is kept in the trace (`vaani_wrote`) |
| Checks written for v1 (F2 label, D2 wording); E1, G2 and the B2 balances too loose | Smoke pack and `compare_probe.py` corrected |

- **Left as they are:** D1 (v1 offers to check the caller's own FD; Vaani has no such offer) and A1 (the log hides v1's words).
- **Watch:** the search embedding took 5-14 s on several smoke turns (normally ~0.1 s); the slowest turn was 16.6 s. Cause not proven.
- **Offline tests:** unit 329 passed, 1 skipped; integration (brain), security and resilience 468 passed; Pipecat 38 passed.
- **Prompt changed, brain restart needed. Not measured on Bedrock:** rerun `compare_probe.py`, then the smoke pack once before the merge.

## Earlier: 21 Dec, Vaani departments as packages; cards on Vaani (ADR 0006; `vaani` branch only)

**Status:**
- the engine (`brain/app/agent/`) knows no department; departments are packages `brain/app/departments/<name>/` with
  their playbook in `brain/content/departments/<name>/playbook.md`, following `research/domain-map.md`: **deposits,
  cards, loans, digital, investments, general** ("products" and "accounts" are gone);
- cards on Vaani: block (temporary or permanent), unblock, channel controls through `card_action`, which runs v1's
  card journey (which card, confirmation line, yes read in code, idempotent bank update, read back, audit, reference);
  no second LLM call; lost or stolen card stays fraud-first on v1;
- policy: a capability runs only in a department that lists it (re-filed otherwise); `AGENT_DISABLED` takes a
  department or a capability name;
- offline tests: unit **265 pass**, 1 skipped; brain integration **392 pass** (new: departments tests, a full card
  block end to end, refusal in cards, lost card to v1);
- The test LLM format probe (7 calls): **6/7**; the miss (a Hinglish balance question filed under general) is fixed in code
  (general holds no own data, so the security check is re-filed to deposits); not re-run;
- not yet measured on Bedrock: A1 and A2 departments (`office-tests.md` (removed, in git)).

- review fixes the same day: lost-card Hinglish words and a model-side `reason` both end in v1's fraud journey;
  search + PII start during the end-of-turn wait (and no unused v1 LLM call there); task stack parks the card
  confirmation for a side question and asks it again; Speed & cost now counts Vaani's tokens and cache;
- offline tests after the fixes: **777 pass**, 1 skipped (unit, integration incl. Pipecat, security, resilience).

- office 21 Dec: A1 7/7; A2 found 5 problems, fixed 22 Dec:
  1. prompt cache 0 on every turn's first call: ConverseStream can't reuse a shared prefix for GPT-5.6 (explicit
     breakpoints are "Responses API only", Luna model card). Streamed replies now go through Bedrock's Responses API
     with a breakpoint after the system message (`BEDROCK_STREAM_API=responses` default, `BEDROCK_CACHE_MODE=implicit`,
     `store` false); refused = Converse from then on, logged. IAM on EKS also needs `bedrock:InvokeModel` on
     `project/default` (deploy/README.md). Not yet measured on Bedrock;
  2. a short new question during an open offer or card confirmation ("What is my account balance?") got the offer
     again (v1's 6-word rule); now a question naming another topic is a new request;
  3. a refused turn now records the passages the model saw and the second call's header;
  4. a plain greeting is answered in code (no LLM call);
  5. `@do resume`: the caller goes back to a parked request, code asks its exact question again;
- docs corrected: architecture-explained §6.2 (the cache was never reused across turns on Converse);
- offline tests: **794 pass**, 1 skipped.

- office A2 v2, 22 Dec: Responses route works and streams; cached 3,301 tokens on every first call from turn 3 (0
  before); first token 0.6–1.1 s with the cache, about the same as without, so prompt size is not what makes the first
  token slow: no two-tier, no prompt-size probe. "Hello" in code (55 ms); balance after an offer asks for the code. Found
  and fixed: (a) the 2-year senior FD row ranked 5th of the rate table's parts and never reached the model: code now
  adds the part that covers the asked tenure (deposits, from the results already ranked); (b) "do your credit cards have
  lounge access?" refused with the CS and Zenith+ passages in front of it: prompt rule for a question about a group;
  (c) "Please block my debit card" after "shall I connect you?" was read as yes ("please"): a new request now isn't.
  RD rate and home-loan documents: rightly refused (not in the KB);
- the 2-year senior FD answer is 7.50% (domestic, under 3 crore, 18 months 1 day to 24 months), checked in the rate card;

- office route test R1, 22 Dec (the 7 A1 turns, both routes, alternating, twice, no hedging): ConverseStream 13/14,
  first token median 944 ms (worst 3,986); Responses 13/14, 988 ms (worst 2,083); whole reply 1,034 vs 1,022 ms. A tie in
  speed and answers; the cache saved no time at ~3,400 tokens. Converse's round-2 hits came from repeating the exact same
  request, which never happens in a live call (A2: Converse 0 cached across turns, Responses 3,301). **Responses stays
  the default**: same speed and answers, ~$0.0007 less per LLM call; ConverseStream is the fallback and a setting. The one
  fail, both routes: the model searched again instead of reading the rate rows it had (round 2 only; costs a second call);
- A2 v3 stopped at T4: the script's "₹" arrived as "?" (Windows PowerShell pipes files as ASCII); scripts now ASCII-only;

- office A2 v3, 22 Dec: **10/11**. Greeting in code; Platinum ₹25,000; RD ₹100; 2-year senior FD 7.50% (the table
  fix works); balance; transactions; lounge access names cards; block confirmed, asked again after the side question,
  cancelled. Failed: the gold-loan processing fee (Rs 750, in the KB). Cache 3,351 tokens from turn 3. Two first tokens
  of 2.5-2.8 s (A2 now prints when a call was hedged);
- RCA, reproduced on this laptop with the real KB in a scratch database (reranker off, as at the office): keyword search
  ranked by `ts_rank_cd` over an OR of the words, which counts repeats and ignores how rare a word is: the gold-loan
  table holding all four words came 23rd, below passages saying "gold loan" again and again; fused 7th, 6 go to the
  model. Fixed: passages holding more DIFFERENT words of the question come first. Real KB, 79 golden questions: hit@1
  51.9 -> 65.8%, hit@3 77.2 -> 84.8%, MRR 0.676 -> 0.769, keyword alone hit@6 70.9 -> 91.1%, hit@6 unchanged 92.4%;
  gold loan 7th -> 1st; keyword query ~2 ms slower (213 chunks). Helps v1 too (same search);

- 22 Dec: "which account?" now asked by code with last four digits (the model asked "the first or the second
  one?"); office **A2 v4 11/11**. Slow first tokens in the last two runs (1.7-5.7 s, hedged, both copies slow: Bedrock at
  the time; route test at a slow moment still to do). Everything found and changed 21-22 Dec, with the search change in
  depth: `research/vaani-office-findings.md`;

**Restart:** brain (new code and content).
- 22 Dec: **seeing how a turn is made, a tools switch, conversation tests.**
  - Each Vaani turn's record keeps the model's header (department, language, `@do` and its arguments), code's decision,
    the task stack before and after (parked and resumed requests), and each LLM call: the messages sent (the system
    message by fingerprint after the call's first turn; `GET /api/v1/agent/system-prompt`), what the model wrote, and
    the reasoning summary when `LLM_REASONING_SUMMARY` is set (OpenAI models return only a summary, never the raw
    reasoning). Shown in the console's answer details and on `/calls` (Evidence and timings); the brain's console
    prints one block per turn (`AGENT_LOG_TURNS`).
  - `AGENT_TOOLS=off`: knowledge answers only, in both engines; own data, keypad, card actions, tickets, journeys and
    fraud steps are "I can't do that for you on this call" plus a colleague of the right team.
  - Found by the new conversation test: "No, leave the card as it is" (a "no" over five words) went to the model and
    the block was neither cancelled nor done. A long "no" now cancels unless it carries a new request.
  - Hindi and Hinglish for "which account?" and the tools-off line (the content test caught them missing). The list's
    "or" is still English in Hindi, as v1's own lists are (`_or_list`).
  - Tests: 4 Vaani conversation/record/switch tests, 1 long-no test, 3 Bedrock reasoning tests; **full offline suite
    805 passed, 1 skipped**; UI build passes (the new panel not yet seen on screen: no brain on the owner's laptop).
    Office scripts: `conversation_probe.py` (C1-C3, or T with tools off), voice call C40.

- office 22 Dec: **B2 Vaani 12/15** (median first words 1,028 ms, total 1,079 ms) vs **B2 v1 11/15** (1,323 / 1,888
  ms); conversations 10/18; tools off 4/4 (reasoning summary shown). Causes and fixes (23 Dec):
  - search: the RATE rule kept only rate-card passages for any rate question. The card's Swadesh row has only a
    minimum balance (its savings slabs sit in one merged cell under Ivy), so "Swadesh savings interest" lost the
    guide's "up to 6.75%" and both engines refused. Now the card wins only if its passages state a rate and name the
    product asked about (`kbmeta.select_sources`). Retrieval itself was not the cause. CPU only, no reindex.
  - "highest senior FD rate": the card's FD table is split over 4 passages; Vaani saw the last one and said 7.50%
    (the true maximum is 7.75%, 30 months 1 day to 36 months; v1's 7.60% was also wrong, the probe accepted it). The
    prompt now gives a highest or lowest only when the whole table is seen, else asks the tenure. Not fixed: the
    split itself (would need a chunking change and a reindex).
  - a new topic while "temporarily or permanently?" was open: the question asked again was history's privacy
    placeholder, and the block was lost. Open questions now carry their own words; a long "no" cancels there too.
  - balance: the model asked "which account?" (and "the inactive one or the active one?"): now it reads up to three.
  - transactions: "in both accounts" was asked which one (`account: "all"` now, newest first, each row with its
    account's last four); the model summed rows up without amounts (now each row with amount, who and status).
  - test scripts: the card block asks "temporarily or permanently?" before its confirmation (correct, the probe
    expected the confirmation at once); the FD-max item now needs 7.75% or a tenure question.
  - Tests: Vaani integration 24 passed (2 new), kbmeta 18 passed (1 new); full offline suite not re-run (paused by
    the owner); not yet re-run on Bedrock.

- office 23 Dec (with the fixes above): **B2 Vaani 13/15** (median first words 865 ms, total 922 ms; v1 11/15, 1,323
  / 1,888 ms); Swadesh, gold loan, Royale, FD max 7.75%, balances all pass; conversations 14/18. (An earlier run the
  same day, by mistake on the old code, gave 8/15: every item where the model searched again failed, so B2 moves a lot
  between identical runs.) Remaining causes, fixed 23 Dec:
  - after the keypad code the model wrote "@do resume" with nothing parked (the block only waited for the code):
    code refused. Now "resume" there runs the request that waited for the code.
  - transactions: the model still summed the rows up without amounts. Code now says them with v1's own lines (amount,
    who, when, status, and the account for "all"); no second LLM call.
  - "FD rate for 13 months": the model asked domestic/NRE/NRO and callable. The playbook now uses the domestic callable
    rate below 3 crore unless the caller says otherwise, and gives regular and senior together (a default for the PM to
    confirm).
  - Tests: Vaani integration 25 passed (+1), unit 306 passed; full offline suite not re-run.

- office 23 Dec, second run (with the fixes above): **conversations 17/18, B2 14/15** (median first words 804 ms,
  total 841 ms). C1 (topic switch in a card block) passes end to end; transactions are read with amounts; fd-13m gives
  7.10% / 7.60%. Left, fixed 23 Dec:
  - C2.3: the model searched again, saw the same rate-card passages twice and wrote @cannot. Now the second call sees
    only new passages (repeats are counted and the model is told to answer from all of them), and a second-call @do
    that names no capability ("@do not") is ignored instead of refusing.
  - minbal-hindi "passed" with only "I'll look up the right information" and no @do. A let-me-check line with nothing
    run is now dropped (refused instead of a broken promise); the Hindi and Hinglish patterns allow words in between;
    the probe now needs a figure or a question.
  - minbal-generic asked "which variant?" without naming any: left as model variance (the probe wants examples).
  - Tests: Vaani integration 27 passed (+2), unit 307 passed (+1); full offline suite not re-run.

- 22 Dec, **card changes need a clear, matching yes** (ADR 0007, shared by v1, Vaani and authored journeys). The strict check
  existed but was never called: "ok let me think" or "yes unblock it" at "Shall I block...?" blocked the card. Now such a
  reply gets the question once more; "connect me to an agent" transfers without changing the card. The Hindi full stop
  no longer sticks to the last word ("हाँ।" was not read as a yes). No LLM calls. Not run on Bedrock or by voice.

- 22 Dec, **the office now works from the Vaani folder** (`D:\Projects\Voice-vaani`); Voice-main is kept only as a backup.
  Added from it: `scripts/install_corporate_ca.sh` and `.gitattributes`. Both Dockerfiles copy that script, and it was
  missing here, so a fresh checkout could not build. `deploy/README.md` no longer names a SQL file that isn't in the repo.
  New `research/scripts/compare_folders.ps1` lists what Voice-main has that Vaani lacks (read-only).

**Restart:** brain (code and content).
**Next:** at the office: B2 and the conversation script once (about 60 LLM calls), then 10 lines by voice
(`office-tests.md` (removed, in git), V1), then the smoke pack; then merge `vaani` into main here.
**Was next:** office A2 v3 (same script) (`office-tests.md` (removed, in git)): route, cache from turn 2, the 5 fixes; then the conversation
set and B2; then fraud as a department.


## Earlier: 20 Dec, Vaani: the one-call agent for products and accounts (ADR 0006; `vaani` branch only)

**Status:**
- built in the `Voice-vaani` folder (branch `vaani`), off by default (`AGENT_ENGINE=v1`); `vaani` turns it on for
  products, accounts and general; every other turn still goes through v1 unchanged;
- offline tests: **696 pass**, 1 skipped (30 new: 24 unit, 6 end-to-end through the API with a scripted model);
- live format check on the test LLM (owner's laptop, 5 calls, `agent_probe.py`): **5/5** after two fixes
  (language from the caller's words, words on the same line as `@do`); first token 160–290 ms;
- not yet measured on Bedrock: office tests S4 (free), A1 (5 calls), A2 (~8 calls) in `vaani-office-setup.md` (removed, in git).

**What changed:** one streamed call writes a header (`@dept`, `@lang`, `@do`) then the words; search starts on the raw
words beside the PII check; the model writes slots (`{acct.1.balance}`), code fills them; policy, capabilities
(`kb_search`, `transactions`, `verify`) and call memory are code; every sentence is checked. `turns.py`, `passages.py`
and `language.py` split out of `conversation.py` (1,876 → 1,801 lines); `SPEED-PLAN.md` removed (superseded by
`research/`). Compose ports, images and model volumes come from `.env`, so a second stack reuses the same images and
models. New fixed line `core.one_moment` (en, hi, hinglish).

**Restart:** brain (new settings; only matters with `AGENT_ENGINE=vaani`).
**Next:** the office results, then the conversation set part 1 on v1 and on Vaani (B2a/B2b).

## Earlier: 9 Dec, phone calls through a media gateway (ADR 0010); Pipecat as the default engine; Edge TTS clips

**Status:**
- offline tests: brain **496 pass**; Pipecat **34 pass** (17 new phone tests + the pipeline on the LiveKit transport);
  `bun run build` passes;
- **live check (owner's laptop, Docker):** `gateway/test_call.py`, real SIP calls through LiveKit SIP → Pipecat →
  brain: PASS. Agent audio came back over SIP (first at 2.7 s), the caller ID reached the brain, keys got a reply, and
  the hang-up was recorded. It found one bug, now fixed: Pipecat also answered SIP participants in other rooms (now
  only `call-` rooms);
- **Docker check:** the same PASS with Pipecat in its Docker image and `setup_trunk.py` / `test_call.py` run through
  `docker compose run` (office-laptop steps in `gateway/README.md`). Fixed: `-v ./folder` mounts an empty folder with
  `docker compose run` (now `${PWD}`, also in voicetest); the test call goes to the SIP container's name, because
  Docker Desktop's UDP loop back to `GATEWAY_IP` stalled after a few calls;
- **not verified:** a call from CUBE or a softphone, brain and Pipecat both in Docker together, a full keypad-verified pass (needs the LLM),
  the console's Pipecat switch clicked through in a browser.

Brain restart needed (`VOICE_ENGINE`, new route `GET /api/v1/voice/engine`). Pipecat service restart needed (phone
webhook, LiveKit packages: `pip install -r requirements-lock.txt`). No migration.

| What | Change |
|---|---|
| Media gateway | New `gateway/`: LiveKit server + LiveKit SIP + Redis, own compose (`compose.host.yaml` for a Linux server), `test_call.py` (a real SIP call, PASS / FAIL), `setup_trunk.py` (calls only from `CUBE_ADDRESSES`; a room per call, named after the number dialled, never the caller's). README: why CUBE still needs it, laptop test with a softphone, production placement, questions for AU |
| Pipecat phone calls | `voice_agent/phone.py`: signed webhook `POST /api/v1/livekit/webhook` → join the room with `LiveKitTransport` → same pipeline and brain link. Caller's number from SIP; keypad code as DTMF; keypad-tone log lines dropped; shared line limit; room deleted at the end (hangs up). On only with `LIVEKIT_URL` + key pair (`/health` `phone_calls`) |
| Engine switch | `VOICE_ENGINE=pipecat` (default) \| `builtin`. The Test console's live call uses Pipecat (same session) and falls back to the built-in engine when Pipecat is down; the Live badge names the engine |
| Voice test clips | `voicetest/synthesize.py`: all 31 clips from `calls.py` with Edge TTS (pauses kept). 31 made, 0 failed; `prepare.py`: 22/22 calls can run |

**Next:** send AU the questions in `gateway/README.md`, then a call from CUBE. Run the voicetest comparison (Pipecat
vs built-in) on the office laptop.

## Earlier: 5 Dec, same Sarvam WebSockets for every voice engine; three-way engine test (ADR 0009)

**Status:**
- offline tests: brain **495 pass, 0 fail** (138 s; 20 streaming, 6 results API); Pipecat **16 pass** (55 s);
- `bun run build` passes; `/voicetest` checked in the browser at 375, 1024 and 1280 px with a synthetic run (deleted);
- **not verified:** real Sarvam sockets from the brain (tests use a fake local server), Docker (not running here),
  and no comparison run yet (it runs on the office laptop).

Brain restart needed (new router, speech providers). No migration.

| What | Change |
|---|---|
| Built-in STT | `STT_PROVIDER=sarvam_realtime`: one Sarvam realtime socket per call (saaras:v4, codemix, keyterms). Our Silero + rules still decide turns and send `speech_start` / `speech_end`; 300 ms of audio is held back so first syllables reach Sarvam. A broken stream → that utterance by request |
| Built-in TTS | `TTS_PROVIDER=sarvam_ws`: one Bulbul WebSocket per call, opened at call start, replaced after an interruption. Fails before audio → that sentence by request (then Edge if Sarvam is out of credit) |
| Pipecat | Reads the brain's names (`sarvam_realtime`, `SARVAM_STT_MODEL`, `SARVAM_STT_STREAM`); model set explicitly; Sarvam-VAD mode keeps Silero as a sensor (levels, timing, noise), noise watch starts at Sarvam's turn end; optional `PIPECAT_SARVAM_SILENCE_MS` / `PIPECAT_SARVAM_THRESHOLD` |
| Engine test | `voicetest/`: three variants (built-in, Pipecat + Smart Turn, Pipecat + Sarvam VAD), rotating order; `summary.json` with a fixed-rule verdict; results in `brain/data/voicetest` |
| Results page | `/voicetest` ("Engine test"): verdict, headline cards, time per stage, every turn, all measures, calls side by side with recordings. API `GET /api/v1/voicetest/runs[/{tag}[/audio/{file}]]` (read only, X-API-Key) |
| Docker | `compose.yaml`: `pipecat` service (:8100) and `voicetest` (profile `test`); brain defaults to the sockets. `pipecat/Dockerfile`. **Fixed:** `.dockerignore` did not let `brain/content/` in, so the brain image could not build |

**Next (office laptop):** record the clips (`voicetest/README.md`), `docker compose up -d --build`, then
`docker compose --profile test run --rm voicetest --repeat 3`, and read `/voicetest`. If the `/pipecat` browser page
can't connect inside Docker, see `pipecat/README.md` "Docker".

## Earlier: 1 Dec, the journey platform (ADR 0011)

**Status:**
- offline tests **469 pass, 0 fail** (110 s, owner's laptop, Pipecat tests included);
- `tsc` and `bun run build` pass;
- the code-vs-flow comparison shows no differences;
- not yet clicked through in a browser; no LLM run (copilot untested on a real model).

Brain restart needed; **new migration 015** (release evidence, capability requests), applied on start.

Fixed while testing:
- saved tests now load the full customer record;
- the consent check now requires that *every* way into an action comes from the "yes" of its confirming question.

| What | Change |
|---|---|
| Capabilities | `services/capabilities.py`: building blocks with typed fields (account balances, card plan, card change). Code still decides permissions and figures |
| Flows | `services/flows.py`: authored journeys (say / ask / use / branch / each / handover / goto / end / legacy) and a validator. Actions need a verified caller and must sit on the "yes" path of their confirming question |
| Pilots | **Balance and hold** (mode `legacy`, so nothing changes until the PM switches it) and **Block a card** (tests only). Per journey: `legacy` / `shadow` (flow compared on the trace) / `live` |
| Libraries | Intents (with a routing check; custom intents reach understanding only when published, otherwise the prompt is unchanged), responses (PM can create `pm.*` sentences, no figures), phrases with variants, capabilities, patterns, capability requests |
| Tests | Saved tests (no LLM), coverage, code-vs-flow comparison (7 callers × 11 requests × 3 languages). Validator errors or a failing critical test block publishing; evidence kept with the release |
| Copilot | Reviewer and drafter on `/journeys` (LLM, only when pressed; suggests, the PM applies) |
| Console | "Test the draft" switch: a call uses the unpublished draft, card actions simulated. Answer details show "Why this was said" (sentence ids, flow steps and rules) |
| `/journeys` UI | Per journey: Overview, Flow (step editor), Wording, Test, Changes; Libraries tab; "New" journey with AI; test evidence on Releases |
| Not done | The other journeys stay in code (migrate one at a time after the pilots run in shadow). No accuracy or latency measured yet |

**Next:** restart the brain; check `/journeys` and the console at 390–1440 px; then switch Balance to `shadow` and
watch real calls.

## Earlier: 26 Nov (2), languages on demand and a responsive UI

| What | Change |
|---|---|
| One file per language (ADR 0011) | `brain/content/catalog.json` now holds English only (66 KB); Hindi and Hinglish are `brain/content/languages/hi.json` and `hinglish.json`. Loaded into the same structure: every sentence still identical, export round trip writes nothing |
| Translate now | On any sentence: pick languages in a dropdown, add an optional note ("more polite"), press Translate now. `POST /api/v1/content/draft/translate` takes `ids`, `languages`, `hint`. Prepare translations takes a language list too. Checked in the UI on the test LLM (1 call): only Hindi rewritten, note applied, Hinglish untouched |
| Languages | Settings › Languages: each language's writing style is editable; a new language (name + style) can be added and gets translations ready, marked "not spoken yet" until a developer adds speech and understanding for it |
| Test console | Rebuilt layout: fills the screen at every size (`100dvh`), chat scrolls on its own, composer pinned at the bottom (auto-growing box, Enter sends, Shift+Enter new line), keypad code shown right above the composer, side cards in a "Details" sheet under 1024 px, long words and links wrap, sample questions on an empty call |
| Whole app | Top bar: one row from 1280 px, menu button + side sheet below (it overflowed 34 px on phones). Agent desk and call audit no longer forced to full height on phones. `/journeys` one column on phones. All 7 pages: **no sideways scroll at 390, 768, 1024, 1440 px** (measured) |
| New UI parts | shadcn `dropdown-menu` and `sheet` (on `radix-ui`, already installed). The shadcn CLI also installed an unrelated npm package `cn`: **removed**, `package.json` and `bun.lock` unchanged |
| Not changed | Logic of the console (sessions, voice, keypad, transfers); no RBAC (as asked) |
| Fill a language (26 Nov, 3) | Settings › Languages shows how many sentences each language is missing and a **Write them all** button (50 per request, repeats until done or no progress, Stop button). A translation in an added language can be removed per sentence; Hindi and Hinglish can't (callers use them: correct or undo instead). Tested offline (a new language filled in 7 rounds); not run on the test LLM (~26 calls) |

## Earlier: 26 Nov, one journey catalogue and the `/journeys` admin page (ADR 0011)

| What | Change |
|---|---|
| One catalogue | 307 fixed sentences from 9 Python files (+ team names) moved to `brain/content/catalog.json`, grouped 9 domains > 27 journeys > steps; 5 duplicates folded into aliases. Prompts in `brain/content/prompts/*.md`. About 1,100 lines of tables removed from code. Every table, prompt and setting compared before and after: **identical** (18 of 18 sections) |
| Releases | Migration 014. One draft; checks (placeholders, no new figures, sayable, no OTP request, no links, script); Hindi and Hinglish written by the LLM when the draft is prepared, never in a call; publish to 1–50% (canary) or all; promote, change share, stop, roll back. Each call keeps its release; traces record `content: {release, arm}` |
| `/journeys` page | Tabs: Journeys (tree, search, edit English, see translations, Organise: add / rename / reorder / move / delete domains, journeys and steps), Prompts (editable and locked), Settings (teams, turnaround days, problem → team), Guardrails and tests (read only), Releases (review, translate, publish, canary comparison, history, roll back) |
| Checked end to end (the test LLM, 5 LLM calls) | Edited a sentence on the page → prepared translations (1 call, good Hindi and Hinglish) → published to 50% → a canary caller heard the new sentence, traces had the right arm, comparison table filled → stopped the canary. Deleted a domain and moved its journey: all 307 sentences still placed. One main-side test turn failed on the LLM's free-tier limit (invalid JSON, then 8,000 tokens per minute), not this change |
| Latency | Nothing added to a call: a lookup is a dict read; one tiny poll query every 5 s per brain copy. Offline suite 99 s vs 98 s |
| Left behind | **Release 1** (the test edit) stays in the history on the owner's laptop database; git's wording is live and the draft is empty |
| Not built | Approval by a second person (needs staff SSO roles); running the smoke set from the page (~50 LLM calls a run); editing test cases on the page; opening hours per team (still `DESK_HOURS`) |

## Earlier: 25 Nov (2), uv removed (the office laptop blocks it)

| What | Change |
|---|---|
| Packages | `uv.lock` → `brain/requirements.txt` (exact pins for Python 3.12, from the old lock: same versions) and `requirements-dev.txt` (pytest; pgserver only below 3.14). `pyproject.toml`: the uv blocks removed, `requires-python = ">=3.12"`, pgserver moved to the `dev` extra |
| PyTorch | Installed first, CPU or CUDA build (the `requirements.txt` header). Docker: `TORCH=cpu` by default (EKS, office laptop; several GB smaller), `compose.gpu.yaml` passes `TORCH=cu128` |
| Dockerfile | Plain `python -m venv` + pip; code used in place (`PYTHONPATH=/app`). Not built here (Docker Desktop not running) |
| Tests | Never use `DATABASE_URL` any more. `TEST_DATABASE_URL` (a `..._test` database, dropped and recreated each run), else a throwaway pgserver. On Python 3.14 (office) set `TEST_DATABASE_URL`. **432 pass** with plain Python (pgserver path); the `TEST_DATABASE_URL` path is not run yet (needs Docker Postgres) |
| Docs | `uv run …` → `python …` in every doc; setup steps rewritten for pip |

## Latest change: 25 Nov, EKS UAT and the handoff (code + docs; brain restart)

| What | Change |
|---|---|
| `/api` prefix | `main.py` `API_PREFIX`. `ops.py` split into `router` (health, metrics at the root) and `api_router` (stats, bench). UI `lib/api.ts` adds `/api` to `NEXT_PUBLIC_API_URL`, and the WebSocket URLs too |
| UI health path | `/healthz` → `/ui-health` (`ui/nginx.conf`) |
| `RERANK=auto` (new default) | On only with a GPU, or `SEARCH_PROVIDER=http|sagemaker` (`config._gpu_search`). The owner's laptop keeps the reranker; the company laptop and EKS turn it off with no setting |
| 6 passages without the reranker | `CONTEXT_CHUNKS_RRF=6` (5 with the reranker). Measured above. The answer model already picks and cites its passages: no extra LLM call |
| Image | `SEARCH_MODELS=embed` (bge-m3 only, 2.2 GB less) for EKS; `download_models.py --embed-only` |
| Compose | The GPU is now optional: `compose.gpu.yaml`. The default runs on the CPU (company laptop) |
| EKS | `deploy/eks/`: `brain.yaml` (ServiceAccount, ConfigMap, Deployment `Recreate`, Service), `ui.yaml`, `ingress.yaml`, `secrets.yaml` (Secrets Store CSI). `deploy/ecs/` and `aws-pilot-guide.md` removed; `deploy/README.md` rewritten |
| Chroma removed | `VECTOR_STORE=pgvector` (default) or `numpy`. The `chroma` extra, its class and 510 lines of `uv.lock` are gone |
| Tests fixed | `test_benchmark` (fake settings lacked `rerank`), `test_personal` (expects the 23 Nov salary wording). `test_rerank_off` left a test product in the shared KB, so later savings questions asked "which one?" (that was the order effect in `test_voice_api` ×2 and `test_review`); it now deletes it |
| Instructions | `AGENTS.md` is the one instruction file (Codex / ChatGPT); `CLAUDE.md` imports it |
| ADR | 0013 |

**Research behind the reranker decision** (owner's ChatGPT notes; Microsoft, AWS and Anthropic guides; the
clouatre-labs benchmark):

| Idea | Verdict |
|---|---|
| RRF top-k straight to the answer model, which picks the evidence | Built: 6 passages, citations already per sentence |
| Small CPU reranker (FlashRank / MiniLM, "~31 ms") | Measured on our KB: ~900 ms with our long passages, and no better at top 5. Not used |
| A separate LLM reranking call | Not built: one more round trip on every KB turn |
| Parallel dense + keyword search; LLM → TTS streaming by sentence; a static opener while searching; short spoken answers (1–3 sentences); compact history; templates for bank data; "which one?" questions when a product is unclear | Already built |
| One LLM call instead of understanding + answer | Not done: understanding decides routing, permissions and bank reads (ADR 0005). Measure first (each call's Speed & cost tab) |
| Speculative work on partial transcripts | Done for understanding on Pipecat calls (10 Dec, `EARLY_UNDERSTANDING`): on final words while the turn is held open, used only for an identical input. Not on interim words (they change; most readings would be thrown away) |

## Issues from earlier sessions: where they stand

| Issue | Status |
|---|---|
| 5 failing tests (23 Nov) | **Solved** (432 pass) |
| Chroma: an extra store, too much | **Solved:** removed |
| ONNX runtime (ADR 0003) | Kept: a CPU option for query embedding (~3x faster) on the company laptop. Try `SEARCH_RUNTIME=onnx` with `download_models.py --onnx --embed-only` |
| Only one brain copy (keypad-code secret and rate limits in memory, B2.3) | Open: fine for UAT (1 pod, `Recreate`); needed before 2+ copies |
| `MIN_DENSE_SCORE` (0.35) not calibrated | **Checked** offline on the golden set (above); kept. Watch `/calls` on real Hindi calls |
| Reranker off: Hindi / Hinglish retrieval not measured | **Measured** in the worst case (above); the real path (English rewrite) still needs the Bedrock smoke set |
| Fix list (`/fixes`): 39 items, all still "open" (nobody ticked them) | 7 Nov (17): mostly LLM limit and system failures before Phase 4, handled since by the fallbacks and the bank-data templates. 16–18 Nov (10): last EMI paid, Rajesh's transfer, the FD-rate failure (system) are handled by templates and fallbacks; "total paid across loans" and "EMIs left" are not built (judge suggestions, owner to decide). 20–21 Nov (12): fixed 23 Nov from the owner's list, except "replacement card delivery time" (not in the KB) and "long transaction list" (reads 3, then offers the rest). Tick them on `/fixes` after a live check |
| Smoke set never run on Bedrock Luna; reasoning effort `low` vs `none` | Open: company laptop (`/bench`) |
| Brain image size (CUDA PyTorch + bge-m3, est. 7–8 GB, not measured) | Open, optional: a CPU-only PyTorch build would cut several GB (only for the EKS image) |
| Live calls on a deploy: does uvicorn let open WebSockets finish within the 300 s grace? | Not verified: check on the first UAT deploy |
| S3 Object Lock / retention, `CALL_ROWS_DAYS` | AU to decide |
| CloudWatch metric filter + alarm on `alert` lines | Infra setup, no code |
| Production cost sheet (100 calls, ECS) | Out of date for EKS; refresh when production is planned. The UAT tab is current |
| `docs/deployment-options-and-costs.md` (+ `.xlsx`) missing | Links now point to the Google Sheet; the guide's §26 text stays as the proposal of 12–15 Nov |

## Next (company laptop)

1. `git pull`. `pip install -e .` in the conda environment. Copy `brain/.env.example` → `brain/.env`: the Bedrock block, `MOCK_BANK=true`, `USE_SYSTEM_CERTS=true`, `DATABASE_URL` for Docker.
2. `docker compose up -d db` (repo root, `PG_PASSWORD` in the root `.env`). `python scripts/download_models.py --embed-only`. `python app.py`. Check that `/health/ready` shows `reranker: off`.
3. `python -m pytest`. Upload the KB on `/kb`. A few text and voice calls.
4. `/bench`: pin this setup. Then `python -m evals.smoke` (Bedrock) and compare with 19/24.
5. `docker compose up -d --build` once, to prove the images build. Then hand `deploy/README.md` to the infra team.

6. Show `/journeys` to the PM. Before a release goes to 100%: run `python -m evals.smoke` on Bedrock against it (or let a canary reach ~100 calls).

## Open questions (owner / PM / AU)

- **Who approves a `/journeys` release?** Today staff on the approved synthetic UAT network can publish (the submitted name is recorded). A second-person
  approval needs staff SSO with roles. Does AU want compliance to sign off wording such as the greeting disclosure?

- **AU:**
  - peak calls at once and the hourly curve; is the line 24×7?
  - retention for recordings and transcripts; Object Lock;
  - who issues bank API tokens;
  - the Cisco set-up: all questions in `gateway/CISCO.md` §5 (A1–A16 coming in, B1–B6 going back to CVP); blockers for the first test call: A14, A15, A10, A11, A12, A13;
  - approved fraud wording;
  - which team takes NRI, forex, merchant and business-loan calls (today: the nearest existing team);
  - may the public website be used as a knowledge source, and who tells us when a rate changes.
- **Product:**
  - "I'm interested in credit cards": ask first what they want, or go straight to spending questions?
  - May the agent suggest an overdraft against an FD?
  - Shared-OTP fraud: transfer straight away?
  - Green FD 7.90%: is it right?
  - From the Cisco headers (`gateway/CISCO.md` §5, C1–C4): greet by name before the keypad check? Header language overrides our default? Ask AU to send the IVR's PIN result? Allow the transfer back to CVP in UAT?
- **Redis at the first multi-copy deployment** (ADR 0002 says yes; the AWS proposal says no). Decide with B2.3.
- **Lost card:** should the caller get a complaint number with date and time? Today no ticket is made. See `docs/rbi-compliance-check.md`.
- **AU compliance:** are RBI's liability directions for small finance banks final? We found only the March 2026 draft. Also approve the "AI assistant" greeting.
- **Judge data:** may redacted transcripts go to the judge model? On Bedrock it is the same model and provider.
- **Calls per container:** 9 or 8 (`MAX_LIVE_CALLS`). Decide after the UAT load check.
- Highest-rate questions from a table can pick the wrong row (the figure check passes any real figure). Better table chunking, or a deterministic lookup?
