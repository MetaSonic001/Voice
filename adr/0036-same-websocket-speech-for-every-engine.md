# ADR-0036: Every voice engine uses the same Sarvam WebSockets; three turn-taking set-ups are compared

- **Status:** Proposed (built and tested offline; the office comparison run decides which set-up stays)
- **Date:** 2026-12-05
- **Deciders:** project owner

## Context

ADR 0034 added Pipecat as a second voice engine. The two engines did not use the same speech services: Pipecat used
Sarvam's realtime STT socket and the WebSocket TTS, while the built-in engine sent one REST request per utterance
(STT) and one HTTP stream per sentence (TTS). Any latency difference between the engines was therefore partly a
difference in speech transport, not in the engine. The owner wants a fair comparison: the same STT model, the same
TTS model, the same LLM, all over WebSockets, so that only turn-taking differs. Sarvam's realtime STT
(`speech-to-text-realtime/ws`, saaras:v4) is its newest streaming API; the older `speech-to-text/ws` is legacy.

## Decision

1. **The built-in engine streams too.** `STT_PROVIDER=sarvam_realtime` opens one realtime STT socket per call
   (`SarvamRealtimeSTT`, `SarvamSTTStream` in `brain/app/voice/providers.py`). Audio flows the whole call; our Silero
   VAD and rules still decide the turn and send `speech_start` / `speech_end` ("manual" endpointing), and the session
   joins the finals of each stretch. `TTS_PROVIDER=sarvam_ws` keeps one Bulbul WebSocket per call (`SarvamTTSSession`),
   replaced after an interrupted sentence. If a socket fails, that utterance or sentence goes by request instead, and
   the existing Whisper / Edge fallback still applies. The old values (`sarvam`, `groq`, `edge`) keep working.
2. **Docker Compose defaults to the sockets** for the brain and runs the Pipecat service, which reads the same names
   (`sarvam_realtime` → its realtime service, the same model, `SARVAM_STT_STREAM`).
3. **Pipecat's Sarvam-VAD mode keeps Silero as a sensor.** Sarvam decides where the turn starts and ends; Silero still
   gives the caller's loudness, the real end of speech for timing, and noise detection, so our call manners keep working.
4. **Three set-ups are compared** on the same recorded calls (`voicetest/`): built-in (Silero + our rules), Pipecat
   with Smart Turn v3, Pipecat with Sarvam's VAD. Results are shown on the UI's `/voicetest` page with a verdict by a
   rule fixed in advance (quality checks first, then the fastest P50; switching engines needs P50 ≥ 150 ms better).

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Same WebSockets for every engine; compare turn-taking only** | A fair comparison; the built-in engine gets streaming STT (B2.6) and a warm TTS socket; one setting name for both | More code in the built-in engine (a stream and a socket per call, plus fallbacks) |
| Compare as they were (REST vs WebSocket) | No change | The result mixes transport and turn-taking: it can't say which engine is better |
| Make Pipecat use REST like the built-in engine | Small change | Tests the older, slower path that neither engine should use in production |
| Sarvam's VAD inside the built-in engine | A fourth set-up | Our turn rules would have to be rebuilt around server events; Pipecat already has that set-up |

## Consequences

- **Easier:** a like-for-like answer to "built-in or Pipecat"; streaming STT in the built-in engine without waiting
  for Pipecat; the comparison is repeatable and visible on a page.
- **Harder / costs:** a long-lived STT socket per live call (Sarvam bills audio time; silence is streamed too, as in
  Pipecat); more failure paths, covered by offline tests with fake sockets.
- **Not verified yet:** real Sarvam sockets from the brain (tests use a local fake server and in-memory sockets), and
  Docker Compose itself (Docker was not running on the owner's laptop).
- **Revisit when:** the office run's verdict is in; or Sarvam changes its realtime protocol.

## Links

ADR 0034 (Pipecat beside the built-in engine), `brain/app/voice/providers.py`, `brain/app/voice/session.py`,
`pipecat/voice_agent/pipeline.py`, `voicetest/README.md`, `ui/app/voicetest/page.tsx`, `compose.yaml`.
