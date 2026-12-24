# Media gateway: phone calls into the voice agent

This folder is the **media gateway**: the piece that takes a phone call from AU's Cisco CUBE and hands it to the voice
agent. It is two open-source LiveKit services and a Redis, in their own containers, on their own server in production.
The app does not depend on it: without it, browser calls work exactly as before.

```
caller ── phone network ── CVP IVR ─REFER─▶ AU's Cisco CUBE ──SIP + RTP (G.711, 8 kHz)──▶ LiveKit SIP
                                                                                              │ Opus 48 kHz (WebRTC)
                                                                                              ▼
                                                             LiveKit server: one room per call  (+ Redis: call state)
                                                                     │ webhook "a caller joined"   ▲ WebRTC (Opus)
                                                                     ▼                             │
                                  brain ◀── WS /api/v1/voice/link ── Pipecat (joins the room as the agent; 16 kHz PCM)
```

**Cisco:** everything AU has told us (PCCE / CVP / Finesse 12.6, REFER with four SIP header values, IP trust, G.711
only), what is built, what is on hold and every open question: [`CISCO.md`](CISCO.md). The whole call, step by step and
checked against the code: `reference/PROJECT-GUIDE.md` §26.3.1. Diagrams: `docs/diagrams/diagrams.md` §17–18.

| Piece | What it does |
|---|---|
| `livekit/sip` | Answers the SIP call from CUBE, receives and sends the RTP audio, reads keypad tones (DTMF, RFC 4733), puts the caller into a new room. Hangs up (BYE) when the room is deleted |
| `livekit/livekit-server` | Holds the rooms. Tells Pipecat a caller has arrived (signed webhook). Carries the audio to Pipecat over WebRTC |
| `redis` | Shared call state for the two LiveKit services. Nothing else |
| `setup_trunk.py` | One-off set-up: which addresses may call in (CUBE only) and "each call gets its own room" |
| `test_call.py` | A real SIP call with no softphone: the gateway dials itself, the agent answers, keys are pressed as DTMF; prints PASS / FAIL. `--say clip.wav` speaks a caller clip over the G.711 leg, `--save reply.wav` keeps what came back over SIP |

The app side is `brain/pipecat_agent/phone.py`, inside the brain: the webhook `POST /api/v1/pipecat/livekit/webhook`, then the same pipeline and
the same brain link as a browser call. The keypad code arrives as DTMF and goes straight to the brain's check: never
speech-to-text, the LLM or the logs.

## Audio: 8 kHz on the line, 16 kHz in the agent

CUBE sends **G.711 only (PCMU or PCMA), 8 kHz mono, 20 ms packets**, and does no transcoding. The agent's voice core
stays at **16 kHz PCM16 for every call**. The conversions happen here, in the gateway, and nothing is converted twice:

| Hop | Format | Converted by |
|---|---|---|
| Caller ↔ CUBE ↔ LiveKit SIP | G.711, 8 kHz, 20 ms (160 bytes) | — |
| LiveKit SIP ↔ the call's room | Opus over WebRTC, 48 kHz | **LiveKit SIP** (G.711 decode and resample in; resample to 8 kHz and G.711 encode out) |
| The room ↔ Pipecat | 16 kHz PCM16, 20 ms frames | **LiveKit SDK** in Pipecat (`LiveKitTransport`, `AUDIO_RATE=16000`) |
| Everything after (VAD, Smart Turn, STT, TTS, mixer, desk audio, recording) | 16 kHz PCM16 | nobody |

So the agent hears phone calls as 8 kHz sound carried at 16 kHz (nothing above ~3.6 kHz), and the caller hears the
agent cut to 8 kHz. Browser calls skip the gateway and the room: the browser sends Opus over WebRTC straight to Pipecat
(`/api/v1/pipecat/offer`). Both arrive at the pipeline as 16 kHz PCM, so everything after the transport is the same.
A browser call routed through CUBE arrives over SIP and takes the phone path.

**Testing phone audio:**
- Simulated, measured: `python tests/voice/engine/run.py --variants pipecat_smart_ai,pipecat_smart_ai_phone` puts the same
  calls through a simulated G.711 line (`tests/voice/engine/phone_line.py`; `--phone-codec pcmu` for µ-law) and shows both on
  `/testing` (the voice-engine run).
- Real, by ear: `test_call.py --say <16 kHz mono WAV> --save reply.wav` (below).
- `tests/integration/pipecat/test_pipecat_phone.py` fails if the phone path is set to any rate but 16 kHz.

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
| **LiveKit SIP + LiveKit server** (chosen, ADR 0010) | Open source (Apache 2.0), Docker images, self-hosted. Pipecat has a ready LiveKit transport | Same pipeline as browser calls; a room per call; Pipecat or another engine can answer; later transfer to AU agents via SIP REFER |
| Asterisk or FreeSWITCH | Classic open-source PBX / media servers | Proven, but needs a separate audio bridge (AudioSocket / mod_audio_stream) we would have to build and secure |
| Pipecat's own SIP transport | SIP handled inside the Pipecat process | Couples telephony to the voice engine; less proven for an SBC like CUBE |
| Cloud SIP (Twilio, Exotel, LiveKit Cloud) | Someone else hosts the gateway | Call audio leaves AU's network: unlikely to pass the bank's review |

## Office laptop: set up, run and check (Docker only)

Everything runs in Docker; no Python venv is needed. Run the commands in PowerShell.

**Once: settings**

The quick way, from the repository root (any Python; it finds this laptop's IP, makes a key pair, writes both files and
never prints the secret). Run it again whenever the laptop changes network:

```powershell
python gateway\configure.py            # add --native if Pipecat runs with Python, not Docker
```

Or by hand:

1. `cd gateway`, then `copy .env.example .env`, and open `gateway\.env`:
   - `GATEWAY_IP` = the laptop's IPv4 address (`ipconfig`, the Wi-Fi or Ethernet adapter, e.g. `10.20.30.40`);
   - `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` = a new pair. Make one with:
     ```powershell
     python -c "import secrets; print('AU' + secrets.token_hex(6)); print(secrets.token_urlsafe(32))"
     ```
   - `CUBE_ADDRESSES` = your laptop's subnet **and** Docker's, e.g. `10.20.30.0/24,172.16.0.0/12` (the test call
     comes from Docker's network).
2. Add the **same** key pair to `brain\.env` (the Pipecat container reads it). Leave `LIVEKIT_URL` out: Docker
   Compose sets it to `ws://host.docker.internal:7880`.
   ```
   LIVEKIT_API_KEY=AU...
   LIVEKIT_API_SECRET=...
   ```

**Every time: start**

```powershell
cd gateway; docker compose up -d; cd ..          # the gateway (LiveKit server, LiveKit SIP, Redis)
docker compose up -d --build                     # the app (database, brain, Pipecat, UI), as before
```

**Once after the first start: tell the gateway which calls to take** (from the repository root; run again if
`CUBE_ADDRESSES` changes. Keep `${PWD}`: with a relative `./gateway`, `docker compose run` mounts an empty folder)

```powershell
docker compose run --rm --no-deps -v "${PWD}/gateway:/gateway" -w /gateway brain python setup_trunk.py
```

**Check it**

- http://localhost:8000/api/v1/pipecat/health shows `"phone_calls": true`.
- A real SIP call, with no softphone (the gateway dials itself, the agent answers, the keys are sent as keypad tones):
  ```powershell
  docker compose run --rm --no-deps -v "${PWD}/gateway:/gateway" -w /gateway brain python test_call.py --digits 123456
  ```
  It ends with `PASS`. The call is then listed on http://localhost:3000/calls (engine `pipecat`, caller
  `90•••••101`), with its recording.
- Phone audio, by ear: speak a test clip into the call over the real G.711 leg and keep the agent's reply as the
  caller heard it (mount `voicetest` too; `reply.wav` lands in `gateway\`):
  ```powershell
  docker compose run --rm --no-deps -v "${PWD}/gateway:/gateway" -v "${PWD}/tests/voice/engine:/voicetest" -w /gateway brain python test_call.py --say /voicetest/audio/clips/en_min_balance.wav --save reply.wav --seconds 30
  ```
  The clips come from `tests/voice/engine/` (`python tests/voice/engine/synthesize.py` makes them if `tests\voice\engine\audio\clips` is empty).

**Use it**

- Phone calls: point a softphone (below) or, later, CUBE at `sip:<number>@<GATEWAY_IP>:5060`.
- Browser calls: the Test console's **Live call** now goes through Pipecat (the badge says "Live · Pipecat"). To go
  back to the built-in engine, put `VOICE_ENGINE=builtin` in `brain\.env` and `docker compose up -d` again.
- Stop the gateway: `cd gateway; docker compose down`. The app works without it (phone calls are then off).

**If the test call says FAIL**

| What you see | Cause | Fix |
|---|---|---|
| `403` / call rejected | The call's address isn't in `CUBE_ADDRESSES` | Add Docker's `172.16.0.0/12`, run `setup_trunk.py` again |
| `sip request timed out` (408) | The test call was sent to `GATEWAY_IP` (`--via`): Docker Desktop doesn't reliably loop a container's UDP back to itself | Leave `--via` at its default (the SIP container's name). A softphone or CUBE calling `GATEWAY_IP` is not affected |
| `python: can't open file '/gateway/...'` | The folder was mounted with a relative path | `-v "${PWD}/gateway:/gateway"`, from the repository root |
| Answered, no agent audio; `docker compose logs brain` shows nothing about the webhook | The gateway can't reach the brain | `PIPECAT_WEBHOOK_URL` in `gateway\.env`; the brain must publish port 8000 |
| `docker compose logs brain` shows `401` on `/api/v1/pipecat/livekit/webhook` | Key pairs differ | Same pair in `gateway\.env` and `brain\.env`, then restart both |
| `404` on the webhook | The key pair isn't in `brain\.env` | Add it, `docker compose up -d` |
| Agent joins but no audio comes back | WebRTC can't reach `GATEWAY_IP` | Check `GATEWAY_IP` is the laptop's current IPv4 (it changes between networks), then `docker compose up -d` in `gateway` |

## Try it with Python instead of Docker (owner's laptop)

Needs Docker Desktop for the gateway itself. Any SIP softphone works as a stand-in for CUBE (for example MicroSIP on
Windows or Linphone).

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
   ..\brain\.venv\Scripts\python setup_trunk.py
   ```
   (Docker only: see "Office laptop" above.)
4. Start (or restart) the brain so it reads `LIVEKIT_URL`. `http://127.0.0.1:8000/api/v1/pipecat/health` then shows
   `"phone_calls": true`.
5. Check it with a real SIP call, no softphone needed (the gateway dials itself; `CUBE_ADDRESSES` must include your
   subnet and Docker's, e.g. `192.168.0.0/24,172.16.0.0/12`):
   ```powershell
   ..\brain\.venv\Scripts\python test_call.py --digits 123456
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
| Firewall (security group) | SIP 5060 (UDP/TCP, or 5061 TLS) and RTP 10000–10100/udp (or your `RTP_PORT_*` range) **from CUBE's addresses only**. 7880 and 50000–50100/udp (or `RTC_PORT_*`) **from the app's subnet only** (Pipecat). Nothing from the internet |
| Secrets | The key pair from Secrets Manager into `.env` on the server and into the Pipecat pod (as for the other keys) |
| Pipecat | Runs where the brain runs (EKS), with `LIVEKIT_URL=ws://<gateway private IP>:7880`. It must be reachable from the gateway for the webhook |
| Check | After set-up, `test_call.py --via <GATEWAY_IP>:5060` on the server (host networking, so no container name) |
| Logs | Container logs to CloudWatch. LiveKit SIP logs SIP headers, which include the caller's number: keep its level at `info` and the log group access-controlled |

Capacity: each call uses one Pipecat pipeline (Sarvam STT/TTS are remote, so this is light), about two RTP ports
and about two WebRTC ports. The default ranges (101 ports each) therefore carry about 50 calls at once. For more, set
`RTP_PORT_START/END` and `RTC_PORT_START/END` in `gateway/.env` (e.g. 10000–11000 and 50000–51000 for a few hundred
calls) and open the same ranges in the security group. Keep the defaults on Docker Desktop: it maps every port one by
one, so big ranges make it slow to start.
`MAX_LIVE_CALLS` on Pipecat is the line limit; calls over it are hung up at once rather than left in silence.

## Questions for AU / Cisco before the first real call

All of them, with why each matters, are in [`CISCO.md`](CISCO.md) §5: calls coming to us (A1–A16: header names and
layout, which Session ID, whether CUBE copies the headers, the codec law, what CVP should get when we are down, IP
addresses, numbers, volumes), calls going back to CVP (B1–B6) and product questions (C1–C4). The ones that block the
first CUBE test call: CUBE's IP addresses (A14), the number to call (A15), PCMA or PCMU (A10), RFC 4733 keypad tones
(A11), SRTP or not (A12), UDP or TCP (A13).

## Not done yet (say so in reviews)

- **Verified on 9 Dec (owner's laptop, Docker Desktop):** `test_call.py` placed real SIP calls through LiveKit SIP,
  with Pipecat run both with Python and **in its Docker image** (`setup_trunk.py` and `test_call.py` also run through
  `docker compose run`, as on the office laptop). Pipecat answered in the `call-` room only, the caller ID reached the brain (call record: caller `90•••••101`,
  engine `pipecat`), the greeting came back over SIP (first audio 2.7 s after answer, the greeting is spoken by
  Sarvam), keypad presses got a spoken reply, hang-up ended the call ("caller hung up") and the recording was saved;
  no keypad digit appears in any log or record. **Not yet:** a call from CUBE itself, a softphone, the brain in Docker
  together with Pipecat in Docker (the brain ran with Python here), and a full "code sent → code keyed → verified" pass (it needs a personal question,
  i.e. the LLM).
- Check on the first call: the keypad digits arrive as DTMF events and the tones are **not** heard in the call audio
  (or the call recording). With RFC 4733 from CUBE they should not be; if they are, CUBE is sending tones in-band.
- Docker Desktop on Windows: RTP through Docker's port mapping and the webhook to `host.docker.internal:8000` work
  (tested). On a Linux server with `compose.host.yaml` neither is needed.
- Transfer to a human agent on the Cisco side (SIP REFER, `transfer_sip_participant`) is not built. The desk hand-off
  inside the app still works.
- Only the Pipecat engine can answer phone calls. The built-in engine would need its own LiveKit bridge.
- The phone leg is 8 kHz G.711. The voice test can now simulate it (`pipecat_smart_ai_phone`), but no phone-line run
  has been made yet, and no real CUBE audio has been heard.
- AU's four SIP header values (Session ID, Token ID, language, name) are **not read**: on hold until AU names the
  headers and their layout (`CISCO.md` §4). Phone calls start in Hindi (`PIPECAT_PHONE_LANGUAGE`).
- `test_call.py --say/--save` (14 Dec) has not been run yet: Docker wasn't running on the laptop where it was written.

Sources: LiveKit SIP (github.com/livekit/sip), LiveKit self-hosting docs (docs.livekit.io/home/self-hosting/),
LiveKit SIP trunks and dispatch rules (docs.livekit.io/sip/), Pipecat LiveKit transport
(docs.pipecat.ai, `pipecat.transports.livekit`).
