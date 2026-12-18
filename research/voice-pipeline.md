# Speech in and out: what we use, why, and what to test

## 1. The pipeline today (Pipecat, inside the brain)

```
audio in ─► noise filter ─► Silero VAD (stop 0.2 s) ─► PrerollSarvamSTT (saaras:v4 realtime, manual endpointing, 600 ms pre-roll)
        ─► Smart Turn v3 (+ fallback 2.5 s) ─► TurnTaker (call manners) ─► brain link ─► Sarvam TTS (bulbul:v4-flash) ─► audio out
```

## 2. Silero + the pre-roll wrapper, or Sarvam's own VAD?

**Recommendation: keep Silero + Smart Turn + the pre-roll wrapper.** The wrapper is not a hack; it is the standard
"prefix padding" that every major platform builds in.

| Option | What happens | Evidence | Verdict |
|---|---|---|---|
| Sarvam VAD (`endpointing` auto) | Sarvam decides when speech starts and ends | Measured 13 Dec: heard every word, but end of speech took ~1.25 s, P50 +600–800 ms | Too slow at the end of each turn |
| Silero without pre-roll (before 18 Dec) | Silero is sure of speech 0.35–0.45 s after the first sound; Sarvam (manual mode) ignores audio before `speech_start` | First word lost on 8/8 clips | Broken |
| **Silero + pre-roll (now)** | Last 600 ms kept between turns and sent right after `speech_start` | First word back on 8/8 clips; no added delay (final text 63–516 ms after speech end) | **Keep** |

Same idea elsewhere: OpenAI Realtime's `server_vad` has `prefix_padding_ms` (default 300 ms) and Gemini Live has
`prefix_padding_ms`, for exactly this reason. Our 600 ms is longer than OpenAI's default because Silero's start is
later (0.35–0.45 s); it could drop to ~500 ms, but it costs nothing to keep.

What could replace the wrapper one day: Pipecat adding pre-roll to its Sarvam service, or Sarvam accepting audio
before `speech_start` in manual mode. Check Pipecat release notes at each upgrade; delete the wrapper then.

### Still open in speech-to-text

| Issue | Idea | Test |
|---|---|---|
| Short pauses cut a sentence into pieces ("…2 year FD? \| Sorry, a 3 year FD.") | One Sarvam piece per turn: no `speech_end` at short pauses; end the piece when Smart Turn ends the turn | **V1**: cleaner text, may add ~100–150 ms (measured once, 18 Dec) |
| "Stop" said alone is not heard as speech | Silero's minimum speech length; try `min_volume` / start threshold for the barge-in path only | Bench D (free) |
| Recording and transcript differ | Sarvam accuracy on Hinglish; key terms list | Look at "Caller speech not used" lines on `/calls` after real calls |
| Language | `language=None` (auto) with codemix | Keep; check Hindi calls in B1 |

## 3. End of turn

| Piece | Role | Keep? |
|---|---|---|
| Silero stop 0.2 s | Quick "sound stopped" | Yes |
| Smart Turn v3 (~200 ms model on CPU) | "Is the sentence finished?" from the audio | Yes. Same job as OpenAI's `semantic_vad` and Twilio's Deepgram Flux |
| Fallback 2.5 s + `INCOMPLETE_WAIT_MS` | Wait when Smart Turn says "not finished" | Retune with V2 numbers (`held=timeout` count on real calls) |
| LLM turn check (`turn_completion=llm`) | The understanding call also says "not finished" | In v2, a first field of the one call; no extra call |
| Early understanding | Brain reads the words while the turn is held | Keep, and extend: **start the search early too** (plan §5.3) |

Research backing early work: "Heard Enough to Act" (early tool calling, ~1.8–2.0 s lead) and endpoint anticipation
papers (see `industry-research.md`). We do the safe part: start reads and searches early, but only speak once the turn
has ended and the final words match.

## 4. Speech out (TTS)

| Today | Idea | Evidence / test |
|---|---|---|
| Brain sends checked sentences one by one; Pipecat speaks each | Keep. First sentence short (a clause) so TTS starts sooner | Sarvam WebSocket TTS starts when `min_buffer_size` (default 50 chars, range 30–200) is reached, or on `flush`. Send a flush per sentence |
| Pipecat first audio to the ear ~440 ms vs built-in ~240 ms | Cause unknown: compare Pipecat's Sarvam TTS settings (buffer, flush, sample rate) with the built-in engine's | **V2** |
| Pronunciation fixes in `catalog.json` | Move to `content/pronunciation.json` (plan §4.5) | — |

## 5. Barge-in

Keep `classify` mode (volume dip, then decide from the words; backchannels "haan/ok/hmm" resume). It matches Twilio's
advice: tune interruption sensitivity per environment and track the interruption rate. Open: bench B (a 600 ms pause
drops the rest of the sentence) and D (stop word alone).

## 6. The built-in voice engine (`brain/app/voice/`)

About 1,900 lines doing the same job as Pipecat, kept as a fallback (`VOICE_ENGINE=builtin`). With Pipecat the default
for browser and phone, it is double code. Decision **D4**. If removed: also `tests/` for it, the engine test's
`builtin` variant, its settings, the console's Voice menu entry, and the PROJECT-GUIDE sections.

## 7. Sources

- OpenAI Realtime VAD (`server_vad`, `semantic_vad`, `prefix_padding_ms`): https://developers.openai.com/api/docs/guides/realtime-vad
- Gemini Live capabilities (`prefix_padding_ms`, sensitivity, manual activity start/end): https://ai.google.dev/gemini-api/docs/live-api/capabilities
- Sarvam STT WebSocket (VAD signals, flush, sensitivity): https://docs.sarvam.ai/api-reference/speech-to-text/transcribe/ws
- Sarvam TTS `min_buffer_size` and flush: https://docs.sarvam.ai/api/api-guides-tutorials/text-to-speech/how-to/set-buffer-size-to-start-processing
- Twilio interruption handling: https://www.twilio.com/en-us/blog/insights/ai-voice-agent-interruption-handling
