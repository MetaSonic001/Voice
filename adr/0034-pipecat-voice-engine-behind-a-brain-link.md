# ADR-0034: A Pipecat voice engine beside the built-in one, joined to the brain by a link

- **Status:** Proposed (built and benched for comparison; the choice between the two engines is open). The "own venv
  and process" part is superseded by [ADR 0038](0038-pipecat-inside-the-brain-process.md): the engine now runs inside
  the brain; the brain link stays.
- **Date:** 2026-12-01
- **Deciders:** project owner

## Context

ADR 0002 and 0011 rejected Pipecat (3–4 Nov) because it lacked our interruption behaviour and is a large dependency,
and said to revisit it when real phone lines arrive. Since then Pipecat reached 1.17 and gained: Smart Turn v3 (an
8 MB audio end-of-turn model, 23 languages including Hindi), turn and interruption strategies, Sarvam's realtime
streaming STT and WebSocket TTS, a native SIP transport, Indian telephony serializers (Exotel and others), and
multi-agent "workers" and Flows in core. Our Sarvam STT is still per utterance (pending B2.6), and telephony is not
built. The owner also wants to know whether Pipecat makes multi-agent orchestration easier.

## Decision

Build Pipecat as a **second voice engine only** (`pipecat/`, its own venv and process), and keep every piece of logic
in the brain. The engine reaches the brain over one WebSocket per call, `WS /api/v1/voice/link`
(`brain/app/api/voice_link.py`): caller turns in, checked sentences out, plus the keypad code, fixed phrases, audit
events, recording audio and the desk bridge. Both engines run side by side; either can be deleted. Our interruption
rules are kept (copied pure functions, a test keeps them identical); Pipecat decides *when* a turn starts and ends.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Pipecat for voice only, brain unchanged, joined by a link** | Same brain, guardrails, audit, evals for both engines; a fair comparison; telephony and Smart Turn come ready-made; voice and logic can scale and change separately | Two processes; ~95 more packages to review; Pipecat's frequent API changes |
| Pipecat for everything (Flows / workers + Bedrock LLM) | One framework; ready-made agent hand-off | Every rule (keypad, "yes", figure check, people-only, PII) re-built in tools; the LLM picks transitions unless forced in code (breaks invariant 2); evals and audit re-built |
| Pipecat in the brain's process | One process | Not possible today: Pipecat needs protobuf < 7, the brain pins 7 |
| Keep only the built-in engine | Nothing new to review | Streaming STT, telephony transports, turn models and noise filters all still to build |

## Consequences

- **Easier:** telephony (serializers, SIP, DTMF), streaming STT, swapping turn models and noise filters, scaling
  audio separately from the LLM-bound brain, adding domain specialists in the brain without touching the voice side.
- **Harder / costs:** a second service to deploy and watch; a dependency review of Pipecat, aiortc, PyAV and the
  Sarvam SDK; pinning and re-testing on every Pipecat upgrade; Smart Turn's long waits when it judges a finished
  question unfinished (tunable: `PIPECAT_SMART_TURN_STOP_MS`).
- **Revisit when:** the bench and live calls on Bedrock and 8 kHz phone audio are in (`pipecat/COMPARISON.md`), and
  AU confirms the Cisco hand-off. Then accept one engine and mark this or ADR 0011 superseded.

## Links

`pipecat/README.md`, `pipecat/COMPARISON.md`, `brain/app/api/voice_link.py`, `brain/app/services/live_calls.py`,
ADR 0002, 0011, 0012, 0017.
