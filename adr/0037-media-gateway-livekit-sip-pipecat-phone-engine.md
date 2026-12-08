# ADR-0037: Phone calls come in through a self-hosted LiveKit SIP media gateway; Pipecat answers them

- **Status:** Proposed (built; real SIP test calls through LiveKit pass on a laptop; no call from CUBE yet)
- **Date:** 2026-12-09
- **Deciders:** project owner

## Context

In production, callers reach the agent through AU's Cisco CUBE, a session border controller (SBC). CUBE delivers a
plain phone call: SIP signalling and RTP audio (G.711), keypad tones as RFC 2833/4733. Cisco asked for a media gateway
on our side as well. CUBE secures and normalises the call at AU's edge; it does not stream audio to a bot. Something of
ours must answer the SIP call, handle RTP and DTMF, and give the voice engine an audio stream.

Constraints: call audio should stay inside AU's network and AWS account (no third-party cloud in the path), few and
well-known components, and the gateway must not be tied to one voice engine. The Pipecat engine (ADR 0034) already
has a maintained LiveKit transport.

## Decision

Self-host **LiveKit SIP + LiveKit server** (+ Redis) as the media gateway, in its own folder (`gateway/`), its own
containers and, in production, its own Linux server. Each call becomes a LiveKit room. The gateway sends a signed
webhook to the **Pipecat** service, which joins the room as the agent (`pipecat/voice_agent/phone.py`) and runs the
same pipeline and brain link as a browser call.

- Only calls from CUBE's addresses are accepted (inbound trunk `allowed_addresses`).
- One room per call, named after the number dialled plus a random part: never the caller's number.
- The webhook is checked against the shared key pair; anything unsigned gets 401.
- The keypad code arrives as DTMF and goes straight to the brain's check; keypad-tone log lines are dropped.
- When either side ends the call the room is deleted, which hangs up the phone line.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **LiveKit SIP + server, self-hosted** | Open source (Apache 2.0); Pipecat transport exists; a room per call keeps engines swappable; SIP REFER for later transfers; can run on one VM | Three extra containers (LiveKit, SIP, Redis); RTP over NAT needs care; new to the bank's security team |
| Asterisk / FreeSWITCH | Very proven with Cisco | We'd build and secure our own audio bridge (AudioSocket / mod_audio_stream) to the engine |
| Pipecat's SIP transport | No extra server | Telephony inside the voice engine process; less proven against an SBC; harder to switch engines |
| Cloud SIP (Twilio, Exotel, LiveKit Cloud) | Nothing to run | Call audio leaves AU's network; per-minute cost; unlikely to pass review |

## Consequences

- **Easier:** testing phone calls with any softphone; switching or adding a voice engine (anything that answers the
  webhook and joins a LiveKit room can take calls; the brain doesn't change); transferring calls back to Cisco later.
- **Harder / costs:** one more server to run, patch and monitor; SIP/RTP firewall rules with AU; the built-in engine
  can't answer phone calls without its own LiveKit bridge.
- **Revisit when:** AU requires a specific SBC-certified media server, needs G.729 without CUBE transcoding, or the
  first real-call test shows LiveKit SIP and CUBE don't interwork.

## Links

`gateway/README.md` (why, set-up, production, questions for AU), `pipecat/voice_agent/phone.py`,
`pipecat/tests/test_phone.py`, ADR 0034 (Pipecat engine), ADR 0036 (same speech sockets).
