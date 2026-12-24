# ADR-0010: Phone calls come in through our own LiveKit SIP gateway

- **Status:** Proposed (test calls pass on a laptop; no call from Cisco CUBE yet)
- **Date:** 2026-12-09
- **Deciders:** project owner
- **Was:** 0037

## Context

AU's Cisco CUBE hands over a plain phone call: SIP, G.711 audio, keypad tones. Something of ours must answer it. Call audio must
stay in AU's network and AWS account.

## Decision

Run **LiveKit server + LiveKit SIP + Redis** ourselves, in `gateway/`, on its own Linux server in production. Each call becomes a
room. A signed webhook asks Pipecat to join it, and the same pipeline runs as for a browser call.

- Only CUBE's addresses may call in. An unsigned webhook gets a 401.
- A room is named after the number dialled, never the caller's number.
- Keypad tones go straight to the code check and are not logged.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **LiveKit, self-hosted** | Open source; Pipecat supports it; engines can be swapped; call transfer possible later | Three more containers; new to the bank's security team |
| Asterisk, FreeSWITCH | Proven with Cisco | We'd build the audio bridge |
| Pipecat's own SIP | No extra server | Less proven; ties the phone line to the engine |
| Twilio, Exotel, LiveKit Cloud | Nothing to run | Audio leaves AU's network; cost per minute |

## Consequences

- **Harder:** one more server to patch, and firewall rules with AU.
- **Revisit when:** the first CUBE call doesn't work, or AU requires another media server.
