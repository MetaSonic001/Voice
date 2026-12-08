# Media gateway: phone calls into the voice agent

This folder is the **media gateway**: the piece that takes a phone call from AU's Cisco CUBE and hands it to the voice
agent. It is two open-source LiveKit services and a Redis, in their own containers, on their own server in production.
The app does not depend on it: without it, browser calls work exactly as before.

```
caller ── phone network ── AU's Cisco CUBE ──SIP + RTP (G.711)──▶ LiveKit SIP ──▶ LiveKit server: one room per call
                                                                                        │ webhook "a caller joined"
                                                                                        ▼
                                  brain ◀── WS /api/v1/voice/link ── Pipecat (joins the room as the agent)
```

| Piece | What it does |
|---|---|
| `livekit/sip` | Answers the SIP call from CUBE, receives and sends the RTP audio, reads keypad tones (DTMF, RFC 4733), puts the caller into a new room. Hangs up (BYE) when the room is deleted |
| `livekit/livekit-server` | Holds the rooms. Tells Pipecat a caller has arrived (signed webhook). Carries the audio to Pipecat over WebRTC |
| `redis` | Shared call state for the two LiveKit services. Nothing else |
| `setup_trunk.py` | One-off set-up: which addresses may call in (CUBE only) and "each call gets its own room" |
| `test_call.py` | A real SIP call with no softphone: the gateway dials itself, the agent answers, keys are pressed as DTMF; prints PASS / FAIL |

The app side is `pipecat/voice_agent/phone.py`: the webhook `POST /api/v1/livekit/webhook`, then the same pipeline and
the same brain link as a browser call. The keypad code arrives as DTMF and goes straight to the brain's check: never
speech-to-text, the LLM or the logs.

## Why a media gateway when AU already has CUBE

CUBE is a **session border controller** (SBC): the bank's secure front door for voice. It connects the telephone
carrier to AU's network, hides AU's inside addresses, checks and cleans up SIP, converts codecs and encryption, and
decides which calls go where. What comes out of CUBE is still a plain phone call: SIP signalling and RTP audio
(G.711), with keypad tones as RFC 2833/4733 events.

A voice bot can't take that directly. Something on our side has to **be the far end of the call**: answer the SIP
INVITE, receive and send the 20 ms RTP audio packets, decode G.711, catch the keypad tones, and turn all that into an
audio stream the bot can use. That something is what Cisco calls the media gateway "at your end". CUBE is AU's edge;
the gateway is ours. They talk SIP to each other.

| Option | What it is | For us |
|---|---|---|
| **LiveKit SIP + LiveKit server** (chosen, ADR 0037) | Open source (Apache 2.0), Docker images, self-hosted. Pipecat has a ready LiveKit transport | Same pipeline as browser calls; a room per call; Pipecat or another engine can answer; later transfer to AU agents via SIP REFER |
| Asterisk or FreeSWITCH | Classic open-source PBX / media servers | Proven, but needs a separate audio bridge (AudioSocket / mod_audio_stream) we would have to build and secure |
| Pipecat's own SIP transport | SIP handled inside the Pipecat process | Couples telephony to the voice engine; less proven for an SBC like CUBE |
| Cloud SIP (Twilio, Exotel, LiveKit Cloud) | Someone else hosts the gateway | Call audio leaves AU's network: unlikely to pass the bank's review |

## Try it on a laptop (softphone, no CUBE)

Needs Docker Desktop. Any SIP softphone works as a stand-in for CUBE (for example MicroSIP on Windows or Linphone).

1. `copy .env.example .env` in this folder. Set `GATEWAY_IP` to this laptop's IPv4 (`ipconfig`), make a key pair
   (the command is in the file), and set `CUBE_ADDRESSES` to your own subnet (e.g. `192.168.1.0/24`).
2. Put the **same** key pair in `brain/.env`, plus where Pipecat finds the gateway:
   ```
   LIVEKIT_URL=ws://127.0.0.1:7880          # Pipecat run with python on this laptop
   LIVEKIT_API_KEY=...                       # the same as gateway/.env
   LIVEKIT_API_SECRET=...
   ```
   With the app in Docker (`docker compose up` in the repo root), `LIVEKIT_URL` is set for you to
   `ws://host.docker.internal:7880`.
3. Start the gateway, then tell it which calls to take:
   ```powershell
   cd gateway
   docker compose up -d
   ..\pipecat\.venv\Scripts\python setup_trunk.py
   ```
   (With only Docker: `docker compose run --rm --no-deps -v ./gateway:/gateway pipecat python /gateway/setup_trunk.py`
   from the repo root, with `LIVEKIT_URL=http://host.docker.internal:7880`.)
4. Start (or restart) the Pipecat service so it reads `LIVEKIT_URL`. `http://127.0.0.1:8100/health` then shows
   `"phone_calls": true`.
5. Check it with a real SIP call, no softphone needed (the gateway dials itself; `CUBE_ADDRESSES` must include your
   subnet and Docker's, e.g. `192.168.0.0/24,172.16.0.0/12`):
   ```powershell
   ..\pipecat\.venv\Scripts\python test_call.py --digits 123456
   ```
   It prints how much of the agent's voice came back over SIP and whether the keys got a reply, then `PASS`.
6. Or in a softphone, call `sip:1800@<GATEWAY_IP>:5060` (no account needed; it is allowed by address). The agent
   greets you. Key in the code on the softphone's keypad when asked. The call appears on `/calls` like any other.

The softphone's caller ID is usually not a real mobile, so the agent asks for the registered mobile, as for a
browser call without one. Set the softphone's display number to a demo mobile (`9000000101`) to test the
"known caller" path.

## Production

Run the gateway on its **own Linux server**, not in the app's EKS cluster: SIP and RTP need fixed addresses and
large UDP port ranges, which fit a VM much better than Kubernetes pods.

| | |
|---|---|
| Where | One EC2 instance in `ap-south-1` (Mumbai), in a private subnet, reachable from AU's network over the same private link the bank uses for the app (VPN or Direct Connect). 2 vCPU / 4 GB handles tens of calls; audio is G.711, no transcoding |
| How | `docker compose -f compose.yaml -f compose.host.yaml up -d` (host networking: no Docker NAT in the audio path). `.env`: `GATEWAY_IP` = the server's private IP, `REDIS_ADDRESS=127.0.0.1:6379`, `LIVEKIT_INTERNAL_URL=ws://127.0.0.1:7880`, `PIPECAT_WEBHOOK_URL` = Pipecat's internal address |
| Firewall (security group) | SIP 5060 (UDP/TCP, or 5061 TLS) and RTP 10000–10100/udp **from CUBE's addresses only**. 7880 and 50000–50100/udp **from the app's subnet only** (Pipecat). Nothing from the internet |
| Secrets | The key pair from Secrets Manager into `.env` on the server and into the Pipecat pod (as for the other keys) |
| Pipecat | Runs where the brain runs (EKS), with `LIVEKIT_URL=ws://<gateway private IP>:7880`. It must be reachable from the gateway for the webhook |
| Logs | Container logs to CloudWatch. LiveKit SIP logs SIP headers, which include the caller's number: keep its level at `info` and the log group access-controlled |

Capacity: each call uses one Pipecat pipeline (Sarvam STT/TTS are remote, so this is light) and one RTP port pair.
`MAX_LIVE_CALLS` on Pipecat is the line limit; calls over it are hung up at once rather than left in silence.

## Questions for AU / Cisco before the first real call

| Question | Why |
|---|---|
| CUBE's signalling and media IP addresses | `CUBE_ADDRESSES`, and the firewall |
| SIP transport: UDP, TCP or TLS (5061)? | TLS needs a certificate on the gateway |
| Codec: G.711 a-law (PCMA) or µ-law? Not G.729? | LiveKit SIP takes G.711 (and G.722, Opus). G.729 must be converted to G.711 on CUBE |
| SRTP (encrypted audio) required? | `SIP_MEDIA_ENCRYPTION=require` |
| Keypad tones: RFC 2833 / 4733 (not in-band, not SIP INFO)? | The keypad code depends on it |
| The number(s) (DID) CUBE sends calls to | `PHONE_NUMBERS`, and the room names |
| Which header carries the caller's number (From, P-Asserted-Identity)? | The agent uses it to find the customer; it is still verified by keypad code |
| Hand-off to a human agent: SIP REFER back to CUBE, or a new call? | Transfer to AU's contact centre is not built yet |
| Network path between CUBE and our server (VPN, Direct Connect, MPLS)? | Where the gateway's private IP must be reachable |
| Expected peak concurrent calls | RTP port range, `MAX_LIVE_CALLS`, server size |

## Not done yet (say so in reviews)

- **Verified on 9 Dec (owner's laptop, Docker Desktop):** `test_call.py` placed real SIP calls through LiveKit SIP;
  Pipecat answered in the `call-` room only, the caller ID reached the brain (call record: caller `90•••••101`,
  engine `pipecat`), the greeting came back over SIP (first audio 2.7 s after answer, the greeting is spoken by
  Sarvam), keypad presses got a spoken reply, hang-up ended the call ("caller hung up") and the recording was saved;
  no keypad digit appears in any log or record. **Not yet:** a call from CUBE itself, a softphone, Pipecat running in
  Docker (it ran with Python here), and a full "code sent → code keyed → verified" pass (it needs a personal question,
  i.e. the LLM).
- Check on the first call: the keypad digits arrive as DTMF events and the tones are **not** heard in the call audio
  (or the call recording). With RFC 4733 from CUBE they should not be; if they are, CUBE is sending tones in-band.
- Docker Desktop on Windows: RTP through Docker's port mapping and the webhook to `host.docker.internal:8100` work
  (tested). On a Linux server with `compose.host.yaml` neither is needed.
- Transfer to a human agent on the Cisco side (SIP REFER, `transfer_sip_participant`) is not built. The desk hand-off
  inside the app still works.
- Only the Pipecat engine can answer phone calls. The built-in engine would need its own LiveKit bridge.
- The phone leg is 8 kHz G.711; the voice test (`voicetest/`) measures 16 kHz digital audio, so phone numbers will
  differ a little.

Sources: LiveKit SIP (github.com/livekit/sip), LiveKit self-hosting docs (docs.livekit.io/home/self-hosting/),
LiveKit SIP trunks and dispatch rules (docs.livekit.io/sip/), Pipecat LiveKit transport
(docs.pipecat.ai, `pipecat.transports.livekit`).
