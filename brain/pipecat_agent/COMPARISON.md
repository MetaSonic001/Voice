# Built-in voice engine vs Pipecat voice engine

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0006).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

1 December 2026. Both engines use the **same brain** (understanding, rules, RAG, figure check, keypad, mock bank,
audit, desk), so this compares only the voice layer. Numbers come from runs on the owner's laptop (RTX 3050, the test LLM
LLM, Sarvam speech). Where something was not measured, it says so.

<!-- RESULTS -->

## Feature by feature (1:1)

| Feature | Built-in engine (`brain/app/voice/`) | Pipecat engine (`pipecat/`) |
|---|---|---|
| Transport to the browser | WebSocket with raw PCM; echo cancellation through a WebRTC loopback trick inside the page | Real WebRTC (aiortc): Opus, jitter buffer, packet-loss handling; the browser's echo canceller works directly |
| Transport to a phone line | Not built (Cisco details pending) | Ready-made: Exotel, Twilio, Plivo, Genesys, Asterisk, FreeSWITCH serializers; native SIP (Linux/macOS); DTMF frames |
| VAD | Silero, our thresholds (0.5 start / 0.35 continue) | Silero through Pipecat (0.7 confidence + a loudness floor) |
| End of turn | 700 ms silence, stretched for slow talkers (to 1.5 s), up to 2.5 s for "...and / aur" | Smart Turn v3 (audio model) + the same "...and / aur" rule; or silence 700 ms; or Sarvam's VAD |
| Speech-to-text | Sarvam REST per utterance (or Whisper), started speculatively after 300 ms of silence | Sarvam **realtime streaming** (words while you speak), or REST per utterance, or Whisper |
| Text-to-speech | Sarvam HTTP stream per sentence (or Edge in development) | Sarvam WebSocket stream per sentence (no Edge) |
| Barge-in | Duck to 30%, transcribe the overlap, then noise / echo / "haan" / interrupt | **Same rules** (copied), plus: with streaming STT a stop word or 3+ words stops the agent before the caller finishes. Or Pipecat's own "stop at once" |
| Background-voice filters (before barge-in) | Loudness vs the caller's own voice; 0.3 s echo grace | Same two filters |
| Corrections while thinking | Merged into one question | Merged into one question |
| Unclear speech | Two-signal rule (Whisper metrics) | Same rule (Whisper metrics with the test LLM; Sarvam gives none, so it never fires, as in the built-in) |
| Noise words ("Thank you." hallucinations) | Ignored | Ignored, and a noise turn is dropped within 1.2 s (Pipecat would otherwise hold it open 5 s) |
| Noise filter | Browser's noise suppression only | Browser's + optional RNNoise, Hush (after review) or Krisp (licence) in front of the VAD |
| Keypad code | Page → brain; never STT/LLM/logs | Page or phone DTMF → brain over the link; never STT/LLM/logs |
| Reprompt, goodbye, code reminder | Yes | Yes (same phrases, same release) |
| Greeting / disclosure, audited | Yes | Yes |
| Transfer: hold music, "thank you for waiting", desk audio bridge, callback on timeout | Yes | Yes (music and desk voice mixed at playback time) |
| Recording (stereo, encrypted) | Yes | Yes (the brain records; the agent channel is reported at playback time) |
| Call audit events, voice timings in the trace | Yes | Yes (`engine: pipecat` and the turn mode are in the timings) |
| Typed text during a call | Yes | Yes |
| Voice note (one file → one answer) | Yes (`/api/v1/voice/turn`) | Not needed (the built-in REST route stays available) |
| Phrase audio cache (instant fixed lines) | Yes | No: each fixed line is synthesised (~0.3 s) |
| Edge TTS (free dev voice) | Yes | No (Pipecat has no Edge service) |
| Admission control (`MAX_LIVE_CALLS`) | Yes | Yes, at the service and again at the brain link |

## Guardrails, PII, evals (1:1)

| Concern | Built-in | Pipecat (as built) | If Pipecat replaced the brain too (not done) |
|---|---|---|---|
| Code decides routing and permissions | Brain | **Brain, unchanged** | Would move into Flows node functions: the LLM chooses transitions unless forced in code |
| Card actions need a verified caller and a "yes" | Brain | **Brain, unchanged** | Must be rebuilt in every tool |
| Figure check, unsafe-output check, citations | Brain, every sentence | **Brain, unchanged**: Pipecat only speaks checked sentences | Must be rebuilt as a processor after the LLM |
| PII masking before the LLM, traces, logs | Brain `redact()` | Brain unchanged. New: Pipecat logs transcripts at DEBUG; we run at INFO and mask numbers and e-mails on every line. Pipecat's tracing is off (its spans would hold transcripts) | Same risks, plus history held by Pipecat |
| Keypad code privacy | Never STT/LLM/logs | Same; the code crosses the service only as a page message or DTMF and goes straight to the brain | Same |
| Audit trail (hash chain), recordings, review | Brain | **Brain, unchanged** | Must be rebuilt |
| Offline tests | 451 brain tests | 451 + 4 new brain link tests + 14 Pipecat tests on the real pipeline | Mostly rewritten |
| Smoke / regression / golden sets | Brain (text) | **Still valid**: same brain | Rewritten for the new brain |
| Voice-layer bench | Not before | `pipecat/bench/`: 70 scenarios, both engines, real speech, real Silero and Smart Turn | - |
| Audio evals in the framework | No | Pipecat has `pipecat eval` (scripted or simulated callers, audio mode, LLM judge). Not adopted yet | - |

## Operations and security review

| | Built-in | Pipecat |
|---|---|---|
| Processes | 1 (brain) | 2 (brain + voice service), one extra port and WebSocket per call |
| New dependencies | none | Pipecat core (~20 packages: `openai`, `loguru`, `onnxruntime`, `pydantic`...), aiortc + PyAV (WebRTC), Sarvam and LLM SDKs. 93 packages in the venv. RNNoise would add matplotlib and OpenCV (kept optional) |
| Upgrades | We own every line | Pipecat releases every 2-4 weeks and renames APIs often (`PipelineTask` → `PipelineWorker`, removed `allow_interruptions`, deprecations in 1.15). Pin the version and re-run the 14 tests + bench before upgrading |
| Python | 3.12 / 3.14 | 3.11-3.14 (separate venv: Pipecat needs protobuf < 7, the brain pins 7) |
| Code we maintain for voice | ~1,100 lines (`app/voice/`) + the browser audio code | ~900 lines (`voice_agent/`) + a 140-line browser client, on top of Pipecat's ~100k lines we don't maintain but must trust |
| Scaling | One process holds the call and the logic | The voice service and the brain can scale separately (CPU-heavy audio vs. LLM-bound logic) |

## Multi-agent orchestration (one specialist per domain)

What you were told is half right.

- **True:** Pipecat already has the plumbing. **Flows** (in core since 1.5) gives nodes with their own prompt and
  tools, and code- or LLM-driven transitions. **Workers** (`LLMWorker`, in core) give one specialist per domain with
  its own LLM, prompt and tools, sharing one STT/TTS, with hand-off by `activate_worker()` and a Redis/PGMQ bus to run
  agents on several machines. We would not write that plumbing.
- **Not true: "a harness you never touch".** Each specialist's tools are Python we write and maintain. Every bank
  rule (keypad before personal data, an explicit "yes" before a card action, people-only tasks, the figure check, PII
  masking, "a timeout never means failed") would have to sit inside each tool, or in a shared layer we build. That
  shared layer is what `registry.py`, `guard.py`, `numbers.py` and `privacy.py` already are. Flows and Workers also let
  the LLM pick the hand-off by calling a tool, which breaks invariant 2 ("code decides routing") unless we route from
  code, which is what the understanding step and registry already do.
- **In this codebase, specialists are a moderate step:** the understanding call already labels each request, the
  registry already picks the handler, and `brain/content/` already groups 9 domains and 27 journeys. A "domain
  specialist" = a per-domain prompt and tool subset chosen by the registry: one new module in `services/`. Adding a
  domain is a registry row + handlers + catalogue entries in both designs.
- **With the engine built here you can do both:** the Pipecat service only carries audio, so the brain can grow
  specialists (its way or Pipecat Workers inside the brain) without touching the voice service, and the voice service
  can change (SIP, filters, turn models) without touching the agents. That separation is the real gain for
  multi-agent work, not Pipecat's agent classes.

## Long term

<!-- LONGTERM -->

## How the tests were run

- **Bench** (`bench/run_bench.py`): 70 scenarios in 7 groups, played in real time into each engine. Caller audio is
  real synthesised speech (Edge TTS, male Indian voices, English / Hindi / Hinglish); pauses are cut into one
  sentence at a word boundary, so the intonation before a pause is "still talking". Noises are generated (cough,
  door, keyboard, pink noise) or mixed (four people talking). Both engines get the same perfect recogniser (150 ms),
  the same scripted brain (0.3 s) and the same tone "voice" (100 ms a word), so only the voice layer differs.
- **Filters** (`bench/filter_offline.py`): Hush (PyTorch checkpoint, weights loaded with `weights_only`) and RNNoise
  (Pipecat's filter) run over the noisy scenarios; both are causal, so offline equals live. Then both engines are
  benched on the cleaned audio.
- **Live calls** (`bench/live_e2e.py`): real brain, the test LLM, Sarvam STT and TTS; Pipecat over real WebRTC (aiortc
  playing the browser), built-in over its WebSocket.
- **Limits:** synthetic voices are cleaner than callers; no 8 kHz phone audio yet; one laptop; the live calls are few
  (LLM tokens). Accuracy on Bedrock was not re-run (the brain did not change).
