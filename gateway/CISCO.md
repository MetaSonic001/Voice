# AU's Cisco contact centre and our voice agent: what we know, what we need

The one place for everything AU has told us about their Cisco set-up, what it means for the gateway and the agent,
what is built, what is on hold and why, and every question still open. Written 14 Dec 2026 from AU's notes and a
screenshot of a CVP SIP REFER trace. Update it whenever AU answers a question.

How the gateway itself works and how to run it: [`README.md`](README.md). The full call flow, step by step:
`reference/PROJECT-GUIDE.md` §26.3.1. Diagrams: `docs/diagrams/diagrams.md` §17 and §18.

## 1. What AU told us

**Their environment:** Cisco PCCE 12.6 (the contact centre), CVP 12.6 (the IVR), Finesse 12.6 (the agents' desktop),
existing CTI integrations. Calls enter through **Cisco CUBE** (the voice gateway, a session border controller):
**3 voice gateways in production, 1 in UAT**.

**How the earlier voice bot (another vendor's, "Verloop") was connected:**

| Step | What happened |
|---|---|
| 1. The IVR | Every call goes through the normal CVP IVR first. Only when the bot integration is on, the IVR calls an ESB web service that makes a **Token ID** (50–70 characters) |
| 2. Before the bot | When the caller picks "agent" at certain menus (Banking Services CTD, Loan Services, Reward Points, other card menus), the IVR saves a row in a **custom database**: Cisco Session ID (RouterCallKey / RouterCallKeyDay), Customer ID (CIF), PQ name, self-verified PIN status, ANI, registered mobile, customer name, language, last 3 menus; plus an IVR/voice treatment flag and the intent from the ESB |
| 3. To the bot | The IVR hands the call to ICM, which sends it to the bot's SIP address with a **SIP REFER** (a "please call this address instead" message). Four values ride along in **SIP headers**: Cisco Session ID, language, Token ID, customer name |
| 4. Back from the bot | When the bot transfers to a person, it sends the call back to CVP with SIP headers: **Cisco Session ID** and an **Agent Transfer Flag** (and the intent, "with processable size"). CVP reads them, finds the saved row by Session ID, skips caller authentication, picks the agent skill group from the row (a generic group if it can't), sets an ICM call variable "came via the bot" for the Finesse screen pop, and marks the row "returned from the bot" |
| Failures | If the ESB API or the database insert fails, the call goes **straight to the agent queue, not the bot**. If the bot's Session ID header is **missing**, CVP treats the call as new (full IVR). If the bot sends a **wrong** Session ID, CVP may show the **wrong customer** to the agent |
| Hours | The bot has no business-hours check. The business-hours check happens when the bot transfers to a person |

**The trace (screenshot):** a REFER from CVP to CUBE for a blind (cold) transfer, with the caller's context in a
custom header `X-Verloop-BN: 155163-6845-0&&ENG&&…&&<name>`. Our reading: `&&` separates fields; one is an account or
customer reference, `ENG` is the language, the last is the caller's name. Plus a `Session-ID` header: Cisco's
end-to-end call ID (RFC 7989). **Neither long string is a password or a secret.**

**The SIP trunk:**
- Trusted by **private IP address on port 5060 over UDP**, no username or password (no SIP registration).
- Audio: **G.711 only, 8 kHz mono**. 16 kHz is not possible on G.711 and will not be used.
- **No transcoding on the Cisco side.**

## 2. What it means for us

| Topic | What it means | Status |
|---|---|---|
| Trust by IP, UDP 5060 | Matches the gateway as built: `CUBE_ADDRESSES` lists who may call (`setup_trunk.py`); no SIP password is set | **Ready.** Put all 3 production CUBEs (and the UAT one) in `CUBE_ADDRESSES` |
| G.711, 8 kHz, no transcoding | LiveKit SIP takes G.711 (PCMU or PCMA) itself, so CUBE sends what it sends today and nothing is converted on Cisco's side | **Ready.** See section 3 |
| Calls arrive by REFER | CVP sends the REFER to CUBE; CUBE then sends **us** a normal SIP INVITE. We never see the REFER itself, only the INVITE CUBE makes from it | **Ready** for the INVITE. Whether CUBE copies the headers into it: question A4 |
| Four values in SIP headers | LiveKit SIP can copy chosen SIP headers into the caller's details in the room (`headers_to_attributes` / `include_headers` on our inbound trunk). Pipecat reads those details today for the caller's number (`sip.phoneNumber`) and would read these the same way, then pass them to the brain at call start | **On hold** (section 4) |
| Going back to CVP | LiveKit can send a REFER from our side with our own `X-` headers (`TransferSIPParticipant` with `headers`): Session ID, Agent Transfer Flag, intent | **Not built.** Production-only by the owner's rules (`AGENTS.md`), and it needs AU's answers (B1–B6) |
| Wrong Session ID = wrong customer | We must send back **exactly** the Session ID that came in, never one we make or guess. If none came in, send none: CVP then treats the call as new, which is safe | A rule for when we build it |
| No business hours on the bot | Our agent answers at any hour; CVP applies the hours on transfer | No change |
| API / database failure → agent queue | Calls that reach us normally carry a Token ID. If the brain is down, the caller should also go to the agent queue, not hear silence (question A9) | Open |

## 3. Audio: 8 kHz on the phone line, 16 kHz in the agent

Decided 14 Dec: **the voice core stays at 16 kHz mono PCM16 for every call**. Only the phone line is 8 kHz, and the
conversions happen at its edge, in the gateway. Our code converts nothing.

| Hop | Format | Who converts |
|---|---|---|
| Caller ↔ CUBE ↔ LiveKit SIP | G.711 (PCMU or PCMA), 8 kHz, 20 ms packets (160 bytes) | — |
| LiveKit SIP ↔ the call's room | Opus over WebRTC, 48 kHz | **LiveKit SIP** (decodes G.711 and resamples; on the way out, resamples to 8 kHz and encodes G.711) |
| The room ↔ Pipecat | 16 kHz PCM16 mono, 20 ms frames | **LiveKit SDK** inside Pipecat (`LiveKitTransport`, `AUDIO_RATE=16000`) |
| Pipecat pipeline, Silero, Smart Turn, Sarvam STT and TTS, mixer, desk audio, recording | 16 kHz PCM16 | nobody: all 16 kHz |

So on a phone call the agent hears 8 kHz sound carried at 16 kHz: nothing above about 3.6 kHz, plus G.711's coarse
quantisation. The agent speaks at 16 kHz and the caller hears it cut to 8 kHz by LiveKit SIP. Nothing is converted
twice, and nothing in our code changes between a browser call and a phone call.

**Browser calls** do not use the gateway or a LiveKit room: the browser sends Opus over WebRTC straight to Pipecat
(`/api/v1/pipecat/offer`). Both kinds of call arrive at Pipecat as WebRTC and leave Pipecat's transport as 16 kHz
PCM, so the pipeline after the transport is the same. A browser call routed through CUBE (for example a click-to-call
that becomes a SIP call) arrives over SIP, so it takes the phone path and gets the 8 kHz treatment automatically.

What was **not** built from the "normalise at the WebSocket" proposal, and why: no raw G.711 or 8 kHz audio ever
reaches one of our WebSockets (the brain link carries text, plus 16 kHz audio for the recording), so a G.711 decoder,
per-call resamplers and rate checks at "start" would be code that never runs.

**How to test it:**
- `python tests/voice/engine/run.py --variants pipecat_smart_ai,pipecat_smart_ai_phone` (or the Docker command in
  `tests/voice/engine/README.md`): the same calls with and without a simulated phone line (16 kHz → 8 kHz G.711 → 16 kHz, both
  directions, `tests/voice/engine/phone_line.py`). The `/voicetest` page shows the two side by side: words heard, intent,
  turn-taking, talk-overs, speed. The recordings sound like the phone. `--phone-codec pcmu` for µ-law.
- `gateway/test_call.py --say <clip.wav> --save reply.wav`: a real SIP call through the gateway. The clip crosses the
  SIP leg as real G.711, the agent answers, and `reply.wav` is what came back over SIP. Listen to it.
- `tests/integration/pipecat/test_pipecat_phone.py` fails if anyone changes the phone path away from 16 kHz.
- If the phone-line run shows the speech-to-text getting worse, the next thing to try is sending Sarvam the 8 kHz
  audio directly (its realtime socket takes `sample_rate=8000`), with everything else staying at 16 kHz. Not done:
  only if the numbers ask for it.

## 4. Reading the Cisco headers: why it is on hold

**What it would do:** when CVP sends a caller to us, use the four values in the SIP headers:
- **Language:** greet in the caller's IVR language instead of always Hindi (`PIPECAT_PHONE_LANGUAGE=hi` today);
- **Cisco Session ID:** keep it with the call, to send back on a transfer so CVP finds the caller's saved row;
- **Token ID:** keep it with the call, never in logs or the LLM;
- **Customer name:** greet by name, if AU and the owner want that (question C1).

**What was done earlier, and why it was possible:** on 9 Dec we built reading the **caller's number**. LiveKit SIP
always provides it (`sip.phoneNumber`, from the SIP From header), its meaning is standard, and the mock bank finds
customers by mobile. Nothing about it depended on AU.

**Why the four values can't be built yet:** we don't have the facts the code needs:

| Needed | Do we have it? |
|---|---|
| The header **names** AU will send to us | No. `X-Verloop-BN` is the previous vendor's name (A1) |
| The **layout** inside the value | No. We only guess `&&`-separated fields from one screenshot (A2) |
| Which **Session ID** (RFC 7989 `Session-ID` or RouterCallKey / RouterCallKeyDay) | No (A3) |
| Whether CUBE **copies the headers** from CVP's REFER into the INVITE it sends us | No (A4) |
| The language **codes** (`ENG`, and Hindi's?) | Only `ENG`, from one screenshot (A5) |
| What the Token ID is **for** on our side | No (A6) |
| Whether to greet by name before the keypad check | No: a product decision (C1) |

Building it now would mean guessing every one of these. **What is ready on our side, without any change:** LiveKit
SIP can copy headers into the call's details (a trunk setting in `setup_trunk.py`), Pipecat already reads those
details (as it does for the number), and the brain's call-start message can carry more fields. Once AU answers, the
work is small: the trunk setting, read and check the values, pass them to the brain, keep them masked with the call,
and use the language for the greeting. One check to run first: a community report says headers sometimes don't show
up in the details, so a test call with custom headers comes before the code (LiveKit's outbound call has a `headers` field, so
`test_call.py` needs only a small `--header` option for it; not added yet).

## 5. Questions

### A. For AU's Cisco team: calls coming to us

| # | Question | Why we need it |
|---|---|---|
| A1 | Which **SIP header names** will CVP/CUBE send to us? Will they keep `X-Verloop-BN` or use new names (one header per value is easier)? | To read the four values |
| A2 | If packed in one header: the **exact field order** and separator (`&&`?), which fields can be empty, maximum lengths, the character set (names in Hindi script?) | To split the value safely |
| A3 | Is the "Cisco Session ID" the **RFC 7989 `Session-ID`** header or **RouterCallKey / RouterCallKeyDay**? Which one must we send back? | A wrong ID shows the agent the wrong customer |
| A4 | Does CUBE **copy the headers** from CVP's REFER into the INVITE it sends us (Refer-To with embedded headers, or a CUBE header-passing rule)? | Otherwise nothing reaches us |
| A5 | The **language codes** (`ENG`, Hindi = `HIN`?, others?) | To greet in the right language |
| A6 | What is the **Token ID** for on our side: only to send back, to call an ESB API (which?), or nothing? Is it a secret? | To know whether to keep, send or use it |
| A7 | Are the **last 3 IVR menus** or the **intent** also sent to the bot? (One list says so, another doesn't) | More context for the agent |
| A8 | After the REFER, which header carries the **caller's number**: From or P-Asserted-Identity? Is it the caller's ANI, or CVP's own number? | The agent finds the customer by mobile |
| A9 | If our agent is **down or busy**, what should happen? Which SIP response (503? 486?) makes CVP send the caller to the agent queue instead of leaving them in silence? | "Fail to human" |
| A10 | **G.711 A-law (PCMA) or µ-law (PCMU)?** (Indian networks are usually A-law.) Never G.729? | Which codec the test should use |
| A11 | Keypad tones as **RFC 2833/4733** events (not in-band, not SIP INFO)? | The keypad code depends on it |
| A12 | **SRTP** (encrypted audio) required, or plain RTP inside the private network? | `SIP_MEDIA_ENCRYPTION` |
| A13 | **UDP only?** INVITEs with several custom headers can pass 1,300 bytes, where SIP over UDP may fragment; TCP 5060 is also open on our side | Big INVITEs can be dropped |
| A14 | The **signalling and media IP addresses** of all 3 production CUBEs and the UAT one; the network path to our gateway (VPN, Direct Connect, MPLS) | `CUBE_ADDRESSES`, the firewall |
| A15 | The **number(s)** (DID or SIP URI) CVP will REFER callers to | `PHONE_NUMBERS`, room names |
| A16 | Peak **concurrent calls** to the bot (UAT and production) | Port ranges, `MAX_LIVE_CALLS`, server size |

### B. For AU's Cisco team: calls going back to CVP (for later; production-only today)

| # | Question | Why |
|---|---|---|
| B1 | Back by **REFER to CUBE** (and to which URI), or by a **new INVITE** to a CVP number? | How we transfer |
| B2 | The exact **header names and values**: Session ID, Agent Transfer Flag (values?), intent | CVP reads them |
| B3 | The **intent**: a fixed list of codes, or free text? Maximum size ("processable size")? | So CVP and the screen pop can use it |
| B4 | Does the **CTI web service** that retrieves the caller's intent expect to call an API of ours, or only read the header? | Maybe an API to build |
| B5 | Should our agent also **write to AU's custom database**, or only send headers? | Scope |
| B6 | What does CVP do if the transfer fails (no agent, after hours)? Does the call come back to us? | Our wording to the caller |

### C. For the owner and the product team

| # | Question |
|---|---|
| C1 | Greet the caller **by the name** in the header before the keypad check? Whoever is on the line would hear it |
| C2 | Should the **header language override** our default (Hindi), or should the agent still ask? |
| C3 | The IVR already knows whether the caller **self-verified with a PIN**, but that isn't in the headers. Should we ask AU to send it? (Our keypad code stays required either way unless AU and security agree otherwise) |
| C4 | Lift the "transfer back to Cisco: production-only" rule (`AGENTS.md`) for UAT, once B1–B6 are answered? |

## 6. Sources

AU's integration notes and the CVP REFER screenshot (via the owner, Dec 2026). LiveKit SIP API (inbound trunk
`headers_to_attributes`, `include_headers`; `TransferSIPParticipant` `headers`): https://docs.livekit.io/reference/telephony/sip-api/
· LiveKit cold transfer: https://docs.livekit.io/sip/transfer-cold/ · Community report of headers missing from
attributes: https://community.livekit.io/t/custom-sip-headers-not-appearing-in-participant-attributes/153 · Sarvam
realtime STT (8 or 16 kHz): https://docs.sarvam.ai/api/api-guides-tutorials/speech-to-text/realtime-streaming.md
