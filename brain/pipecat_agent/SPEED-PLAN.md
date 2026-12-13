# Pipecat voice: what to improve next (13 Dec 2026)

The chosen set-up is **Pipecat + Smart Turn v3 + the brain's "finished?" check** (`turn_completion=llm`, the default
since 13 Dec). This file lists what can still be made faster or better, in order, with where in the code and how to
check it. Nothing here is built yet. Each item is tested on this one set-up, before and after, with the voice test
(`--variants builtin,pipecat_smart_ai`, the same 5 calls as `pick-1`: C04, C09, C12, C15, C18).

## Where the time goes now (pick-1, medians)

| Stage | Time | Code |
|---|---|---|
| Caller stops → Smart Turn's verdict | ~410 ms (Silero 200 ms stop + model ~200 ms) | `pipeline.py` `make_vad`, `make_turn_analyzer` |
| Caller stops → final words from Sarvam STT | ~410 ms (Pipecat flushes Sarvam when the caller stops) | Pipecat `SarvamSTTService` |
| Understanding call (Bedrock) | ~1.07 s | `conversation.py` understanding (`llm.json`) |
| Opener spoken (KB questions); search + answer run behind it | answer first token ~1.18 s, hidden by the opener | `conversation.py` `_answer`, `opener_for` |
| First sentence → caller hears it | ~440 ms (built-in engine: ~240 ms) | Sarvam TTS + WebRTC |
| **Total voice-to-voice P50** | **~2.2 s** | |

The understanding call is the largest single piece. Every reply waits for it, because code decides the route from it.

## 1. Quality first: pauses still talked over

C09 (English pause, no "and"), C15 (Hindi pause after "aur"), C18 (Hinglish pause after "ki"): on most runs the agent
answered the first half of the sentence. Being cut off is worse for a caller than waiting 300 ms.

- **How it works now:** with the brain's check on, the old "...and / aur" word rule is off (`turn_taker.py`, the
  `incomplete_rule and not self.ai_turns` line). A turn is held only if the brain's understanding says "not finished"
  (`_reply`, the `unfinished` branch, waits up to `INCOMPLETE_WAIT_MS`).
- **What to find out first** (from `brain/data/voicetest/pick-1/runs.jsonl` and the brain's traces for those turns):
  did Smart Turn call the pause "complete", and did the brain then say "finished" for a half sentence?
- **Likely fixes, smallest first:**
  1. Keep the word rule as a floor even with the brain's check: a sentence ending in "and / aur / ki / matlab" is
     always held. No LLM involved, already written and tested.
  2. Tighten the "finished?" instruction in the understanding prompt (`brain/content/`), with the C09 / C15 / C18
     sentences as examples. Prompt change: smoke set on Bedrock after.
- **Research:** TurnGPT (Ekstedt and Skantze) showed that whether the words form a finished sentence is a strong
  signal for turn ends, which is what the brain's check uses. Smart Turn's makers do not publish Hindi accuracy for
  v3; a community Hinglish fine-tune of Smart Turn reports 72% balanced accuracy, so Hindi pauses are a known weak
  spot. A Hinglish fine-tune is an option later, but needs our own recordings and a security review of the model.

## 2. The brain: ~1.1 s for the understanding call

| Option | Gain (estimate) | Risk / cost | Check |
|---|---|---|---|
| a. Understanding with less reasoning (`UNDERSTAND_REASONING_EFFORT`, now `low`) | 200-500 ms | Routing accuracy on messy sentences | smoke + regression pack on Bedrock |
| b. Stream the understanding JSON and speak the opener as soon as `intent` and `opener` have arrived (put them first in the schema), instead of after the whole JSON | 300-600 ms on KB questions | Code must still decide from `intent` before speaking; a small stdlib partial-JSON reader | unit tests + voice test |
| c. Bedrock prompt caching for the long fixed part of the understanding prompt | AWS reports up to 85% lower time to first token on long prompts | Only some models support it: check GPT-5.6 Luna in Mumbai first | trace `understand_ms` |
| d. Answer with less reasoning (`ANSWER_REASONING_EFFORT=none`; the config already calls this "the first thing to try") | 100-300 ms where no opener hides it | Answer quality; the figure check stays | golden set (paced) |
| e. Start understanding on Sarvam's partial words before the turn ends (today it starts when Smart Turn holds the turn) | up to ~400 ms | One wasted call when the words change; cost | `early_understanding` counters |

My order: **a**, then **b**, then **c**. Each is measured alone.

## 3. Voice to the ear: ~440 ms against ~240 ms built-in

- Pipecat sends each sentence to Sarvam and flushes it at once (checked in Pipecat's `tts_service.py`), so the TTS
  call is not the obvious cause. The likely cause is the WebRTC path (Opus encoding, the browser's jitter buffer),
  which the built-in engine's WebSocket does not have.
- **First:** turn on Pipecat's per-service metrics (`enable_metrics`) to split Sarvam's time to first audio from the
  transport. Then decide.
- Small option: Sarvam's own Pipecat/LiveKit guide suggests `min_buffer_size` 30 instead of 50 for short first
  sentences (`make_tts`, `SarvamTTSService.Settings`). Probably 20-50 ms.
- On the phone path (LiveKit SIP) the transport is different: measure there, not only in the browser.

## 4. The lost first word ("What")

Every Pipecat run loses the caller's first word on C01 (English word error rate 15-30%); Sarvam VAD did not. Likely
causes: the audio sent to Sarvam starts late (no pre-roll before Silero's 200 ms start), or the input is held while
the greeting ends. Find out by logging when the first audio reaches `SarvamSTTService.run_stt` against the clip's
start. A fix would keep the last ~300 ms of audio and send it when speech starts.

## 5. Smart Turn's model time (~200 ms)

Smart Turn runs on 1 CPU thread (Pipecat's default). Its makers report 12 ms on a modern AWS CPU, so our ~200 ms is
mostly the laptop sharing its CPU with search and the PII model. On EKS: measure first. Pipecat's notes suggest
`OMP_NUM_THREADS=1` and `OMP_WAIT_POLICY=PASSIVE` to stop thread fights; 2 threads only if measured faster under load.

## Before UAT / deployment

| What | Why |
|---|---|
| Voice test with phone-quality audio (8 kHz) | Smart Turn and Sarvam were tested with 16 kHz browser audio; CUBE calls are narrowband |
| A few calls at once on the EKS node (1 CPU node) | Silero, Smart Turn, search and the PII model share the CPU; one-call numbers will not hold under load |
| Turn metrics in CloudWatch: voice-to-voice P50/P90, held turns, ended by the brain | to see regressions on real calls |
| WebRTC needs UDP (or a TURN server) on EKS for browser calls | phone calls go through LiveKit instead |
| The laptop slowdown after idle was Windows memory, not the code | EKS pods have their own memory (request 6Gi); not expected there |

## Sources

- Smart Turn v3: [Daily blog](https://www.daily.co/blog/announcing-smart-turn-v3-with-cpu-inference-in-just-12ms/),
  [v3.1 notes](https://www.daily.co/blog/improved-accuracy-in-smart-turn-v3-1/),
  [Pipecat docs](https://docs.pipecat.ai/server/utilities/turn-detection/smart-turn-overview),
  [Hinglish fine-tune](https://huggingface.co/abhishek-040010/smart-turn-hinglish)
- Sarvam: [Pipecat production guide](https://docs.sarvam.ai/api/integration/pipecat-production-guide),
  [LiveKit best practices](https://docs.sarvam.ai/api/integration/livekit-production-best-practices.md)
- Bedrock: [prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html),
  [latency-optimized inference](https://aws.amazon.com/blogs/machine-learning/optimizing-ai-responsiveness-a-practical-guide-to-amazon-bedrock-latency-optimized-inference/)
- Turn-taking research: [TurnGPT](https://arxiv.org/pdf/2010.10874),
  [Voice Activity Projection, real time](https://arxiv.org/pdf/2401.04868),
  [multilingual VAP](https://arxiv.org/pdf/2403.06487),
  [Endpoint anticipation (2026)](https://arxiv.org/pdf/2606.13450), [DualTurn](https://arxiv.org/pdf/2603.08216)
- Overview: [ElevenLabs on voice agent latency](https://elevenlabs.io/blog/voice-agent-latency-optimization)

These were read as search summaries, not full papers. The numbers from vendors are their own claims; ours come from
the voice test.
