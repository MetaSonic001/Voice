# ADR-0009: Speech → text → speech, with Pipecat inside the brain process

- **Status:** Accepted
- **Date:** 2026-11-04, updated 2026-12-14 (Pipecat chosen as the default)
- **Deciders:** project owner
- **Was:** 0011, 0012, 0034, 0036, 0038

## Context

The engine must know when the caller has finished, tell a real interruption from "hmm" or echo, and start speaking fast. The
bank needs the text of every step. We first built our own engine. Pipecat later gained Smart Turn v3 (Hindi included), Sarvam's
streaming speech and phone transports, which we would otherwise build.

## Decision

1. **Speech-to-text → agent → text-to-speech,** streamed sentence by sentence. Sarvam does both speech parts over WebSockets.
2. **Pipecat is the default engine** (`VOICE_ENGINE=pipecat`) and only the voice layer. It imports nothing from `app/` and
   reaches the conversation over one link (`WS /api/v1/voice/link`).
3. **It runs inside the brain process,** or as a second container in the same pod (`deploy/eks-pipecat-sidecar`).
4. **Silero hears speech, Smart Turn decides the caller has finished,** and our own rules handle interruptions. "Turn mode llm" was
   tried and removed.
5. **The built-in engine stays as the fallback.** In the browser it sends plain audio over a WebSocket and plays through a WebRTC
   loop in the page, so Chrome removes the agent's own voice from the microphone. Pipecat's browser calls use WebRTC directly.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Pipecat for voice only, inside the brain** | One service to deploy; same checks and audit; phone support ready | About 95 more packages; shares the brain's CPU; a native crash takes both down |
| Pipecat as its own service | Separate restarts | A second deployment for UAT |
| Pipecat for everything | One framework | Every bank rule rebuilt inside its tools |
| Only our own engine | Nothing to review | Turn models and phone transports still to build |
| Speech-to-speech model | Fastest, natural | No text to check before it is spoken |

## Consequences

- **Harder:** a big PDF upload during a call can add jitter (not measured). Each Pipecat upgrade needs a re-test.
- **Revisit when:** calls show crashes or CPU trouble (use the second container), or 8 kHz phone tests are in.
