# Pipecat voice engine

A second voice engine for the AU voice agent, built on [Pipecat](https://github.com/pipecat-ai/pipecat) 1.17
(BSD-2). It replaces **only the voice layer**: listening, end of turn, interruptions, speech-to-text, text-to-speech
and the call's audio transport. **Everything else stays in the brain**, unchanged: what the caller wants, what the code
allows, RAG and the figure check, the keypad code, the mock bank, card actions, fixed sentences and their releases,
PII masking, the hash-chained audit, the encrypted recording, the agent desk, the post-call review and the call record.

Since 10 Dec 2026 it runs **inside the brain process** (ADR 0038): this package (`brain/pipecat_agent/`) is served by
the brain under `/api/v1/pipecat`, uses the brain's venv and `brain/.env`, and still talks to the conversation only
over the brain link, on loopback. It imports nothing from `app/`, so it can be split out again without changes.

The comparison with the built-in engine (numbers, verdict, long term): [`COMPARISON.md`](COMPARISON.md).

## How it fits

```
Browser (Test console)  ──WebRTC audio + data channel──▶  Brain :8000 /api/v1/pipecat  ──WS /api/v1/voice/link──▶  the conversation
                                                         (this package, same process)      (loopback)            (unchanged logic)
Built-in engine:  Browser (/ console)  ──WS /api/v1/voice/stream (PCM)──▶  Brain :8000 (brain/app/voice/)
```

One call's pipeline (`pipecat_agent/pipeline.py`):

```
transport in (+ noise filter: none | RNNoise | Hush | Krisp)
 → Silero VAD → speech-to-text (Sarvam realtime streaming | Sarvam REST | Groq Whisper)
 → UserTurnProcessor (Pipecat turn strategies: Smart Turn v3 | silence | Sarvam VAD)
 → TurnTaker (our call manners; asks the brain over the link)
 → Sarvam Bulbul TTS (WebSocket; voice and language per sentence)
 → transport out (+ CallMixer: ducking, hold music, desk audio, recording tap)
```

| File | What |
|---|---|
| `pipecat_agent/server.py` | The router the brain includes: `POST /api/v1/pipecat/offer` (WebRTC offer → answer, starts a call), `GET /api/v1/pipecat/health` |
| `pipecat_agent/pipeline.py` | Builds one call's pipeline from the settings (STT, TTS, VAD, turn strategies, filter) |
| `pipecat_agent/turn_taker.py` | The call's manners: barge-in check, unfinished sentences, noise, keypad, reprompts, hold, desk |
| `pipecat_agent/brain_link.py` | The call's WebSocket to the brain (protocol: `brain/app/api/voice_link.py`) |
| `pipecat_agent/mixer.py` | At playback time: ducking, hold music, the desk person's voice, the agent channel for the recording |
| `pipecat_agent/rules.py`, `assets.py` | Copies of the brain's pure turn rules, hold music and STT vocabulary (a test keeps them identical) |
| `pipecat_agent/hush.py` | Hush (Weya AI) noise and background-voice filter, via its native library (needs security review) |
| `pipecat_agent/logs.py` | Loguru with redaction: numbers of 4+ digits and e-mails are masked in every line |
| `pipecat_agent/testing.py` | Offline kit: bench transport, scripted STT, tone TTS, fake brain link |
| `tests/integration/pipecat/` | Call-behaviour tests on the real pipeline, phone calls, unit tests, and the engine served by the brain (run with the brain's tests) |
| `tests/voice/turntaking/` | The side-by-side bench, the live end-to-end driver, the filter tests |

## Run it

Nothing separate to start: `python app.py` (in `brain/`) serves the engine too. Its packages are in
`brain/requirements.txt` (`pyproject.toml` on the office laptop). If they are missing or broken the brain still starts,
logs `pipecat engine not loaded`, and the console falls back to the built-in engine.

**On its own** (a second container in the brain's pod on EKS, `deploy/eks-pipecat-sidecar`, or to try it on a laptop):
set `PIPECAT_IN_BRAIN=false` for the brain, then `.venv\Scripts\python -m pipecat_agent` in `brain/` (port 8100,
`PIPECAT_HOST` / `PIPECAT_PORT`). It serves the same `/api/v1/pipecat/...` paths plus `/health` and `/health/ready`
(ready = the brain answers), and reaches the brain at `PIPECAT_BRAIN_URL` (default `http://127.0.0.1:8000`). The
console still calls the brain's address, so on a laptop it keeps using the engine inside the brain; on EKS the load
balancer sends the Pipecat paths to the second container.

Then start a **Live call** on the Test console (`/`); its **Voice** menu picks Pipecat or the built-in engine and Pipecat's modes. The UI reaches
the engine at the brain's own address (`NEXT_PUBLIC_API_URL` + `/api/v1/pipecat`). Settings and keys come from `brain/.env`.

Behind the office proxy, `USE_SYSTEM_CERTS=true` in `brain/.env` covers this engine too: the brain sets up the Windows
certificate store at start, before any call opens a Sarvam or Groq connection.

## Docker

`docker compose up -d --build` (repo root) builds it into the `brain` image (`brain/Dockerfile`); there is no separate
service. The engine test (`voicetest/`) runs in the same image on the Docker network, so its calls always connect.

The Test console's live call sends audio over WebRTC (UDP). The container's own address can't be reached from
Windows, so the call connects only when the browser answers the container back through Docker's NAT, which normally
works once the microphone is allowed (Chrome then shares the laptop's real address). Not tested here: Docker was not
running. If the page never connects, turn on host networking in Docker Desktop (Settings > Resources > Network,
"Enable host networking") and add `network_mode: host` to the `brain` service, or run the brain outside Docker.

## Modes (per call on the page, or as defaults in `brain/.env`)

| Setting | Values | Default |
|---|---|---|
| `PIPECAT_TURN_MODE` | `smart_turn` (Smart Turn v3 + our "unfinished sentence" rule), `silence` (700 ms like the built-in), `sarvam_vad` (Sarvam's own VAD ends the turn; Silero stays as a sensor for loudness, timing and noise, so our call manners still work) | `smart_turn` |
| `PIPECAT_SARVAM_SILENCE_MS`, `PIPECAT_SARVAM_THRESHOLD` | `sarvam_vad` only: Sarvam's end-of-speech silence and speech threshold | Sarvam's own |
| `PIPECAT_BARGE_IN` | `classify` (duck, then decide: noise / echo / "haan" / real), `pipecat` (any speech stops the agent) | `classify` |
| `PIPECAT_NOISE_FILTER` | `none`, `rnnoise`, `hush`, `krisp` | `none` |
| `PIPECAT_STT` | `sarvam` (realtime socket; the brain's `sarvam_realtime` means the same), `sarvam_http` (per utterance), `groq` | the brain's `STT_PROVIDER` |
| `SARVAM_STT_MODEL`, `SARVAM_STT_STREAM` | the brain's names: `saaras:v4` / `saaras:v3`; `fast` / `balanced` (`PIPECAT_SARVAM_STREAM` overrides) | `saaras:v4`, `fast` |
| Timings | `END_SILENCE_MS`, `INCOMPLETE_WAIT_MS`, `NO_INPUT_S`, `CODE_WAIT_S`, `HANDOFF_WAIT_S` | the brain's values |

## Phone calls (the media gateway)

Phone calls from AU's Cisco CUBE come in through the media gateway in `gateway/` (LiveKit SIP + LiveKit server,
ADR 0037; set-up and the "why" in `gateway/README.md`). Each call is a LiveKit room. The gateway calls
`POST /api/v1/pipecat/livekit/webhook` (the brain) when a phone caller joins; the engine checks the signature, joins the room as
the agent with Pipecat's `LiveKitTransport` and runs the same pipeline and brain link as a browser call
(`pipecat_agent/phone.py`). The caller's number (from SIP) is passed to the brain as for a browser call; the keypad code
arrives as phone DTMF. When the call ends, the room is deleted and the gateway hangs up.

| Setting (in `brain/.env`) | |
|---|---|
| `LIVEKIT_URL` | The gateway, e.g. `ws://127.0.0.1:7880`. Docker Compose sets `ws://host.docker.internal:7880` (`PIPECAT_GATEWAY_URL` to change it) |
| `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | The same pair as `gateway/.env`. Phone calls are off unless all three are set (`/health` shows `phone_calls`) |
| `PIPECAT_PHONE_LANGUAGE` | The greeting's language for phone callers (default `hi`; the caller can switch) |

Browser and phone calls share one line limit (`MAX_LIVE_CALLS`); a phone call over it is hung up at once.

**Switching engines for phone calls.** The gateway only knows "send a webhook, then someone joins the room". Another
engine that does the same takes over by changing `PIPECAT_WEBHOOK_URL` in `gateway/.env`; the brain does not change.
The built-in engine has no LiveKit bridge yet, so today only Pipecat answers the phone.

## Switching between engines, or removing one

Both engines run side by side against one brain. Nothing in the brain's logic knows which engine carries a call.

| You want | Do |
|---|---|
| **Pipecat by default, ours as the fallback** (the default) | `VOICE_ENGINE=pipecat` in `brain/.env`. The Test console's live call goes through this engine (same session, keypad, desk hand-off and audit); if the service isn't reachable the call uses the built-in engine and says so. The "Live" badge shows which engine carries the call |
| **Back to our own engine** | `VOICE_ENGINE=builtin` in `brain/.env` and restart the brain. Nothing else changes; the console's **Voice** menu can still pick Pipecat for one call |
| Use both (compare) | Run the brain and the UI. The console's **Voice** menu picks the engine per call; `voicetest/` plays the same calls into both |
| **Only Pipecat** | Set `VOICE_ENABLED=false` in `brain/.env` (the built-in voice routes and audio libraries are not loaded; the link still works). To delete the code too: remove `brain/app/voice/`, `brain/app/api/voice.py`, the `/` page's live-call and voice-note parts and `ui/lib/live-call.ts`, `mic.ts`, `worklets.ts`, `echo-safe-output.ts`; remove `tests/test_voice_session.py`, `test_voice_api.py`. The desk, the audit and the link do not import `app/voice/` (the live-call registry is in `app/services/live_calls.py`). `pipecat/tests/test_parts.py` skips its "same rules" check when the brain's copy is gone |
| **Only the built-in engine** | `VOICE_ENGINE=builtin`; to remove it entirely, delete `brain/pipecat_agent/`, `_include_pipecat` in `brain/app/main.py`, `tests/integration/pipecat/`, `ui/lib/pipecat-call.ts` and the console's Pipecat branch in `ui/app/page.tsx`. Optionally remove `brain/app/api/voice_link.py`, its two lines in `brain/app/main.py` and `tests/test_voice_link.py` (harmless to keep: nothing connects to it) |

## Tests and the bench

```powershell
cd brain
.venv\Scripts\python -m pytest -q tests\pipecat                  # pipeline + phone tests, about 1 min, no network
.venv\Scripts\python pipecat_bench\make_audio.py                  # once: the caller clips (Edge TTS, free)
.venv\Scripts\python pipecat_bench\run_bench.py builtin           # 70 scenarios, ~12 min, no LLM / STT cost
.venv\Scripts\python pipecat_bench\run_bench.py pipecat --turn smart_turn --barge classify
.venv\Scripts\python pipecat_bench\report.py                      # the tables in COMPARISON.md
.venv\Scripts\python pipecat_bench\live_e2e.py                    # real calls on both engines (costs LLM + Sarvam)
```

## Security notes

- Provider keys are read from `brain/.env` as `SecretStr`. Keep the Brain link on the trusted UAT network.
- Keypad codes: page message or DTMF (phone keypad via the gateway) → the brain's `verify` over the link. Never STT, never the LLM, never our logs.
- Logs: Pipecat writes transcripts at DEBUG; we run at INFO and mask 4+ digit numbers and e-mails on every line.
  Lines about keypad tones (DTMF) are dropped altogether. The phone webhook only accepts calls signed by the gateway.
- Pipecat's OpenTelemetry tracing is **off** (its spans would carry transcripts). Turn it on only with a redacting exporter.
- Hush: the native library is a binary from a small publisher. Build it from its Rust source or get it reviewed first.
- New dependencies: Pipecat core (~20 packages incl. `openai`, `loguru`, `onnxruntime`) + aiortc/PyAV (WebRTC) +
  the Sarvam SDK + Groq SDK + the LiveKit SDKs (`livekit`, `livekit-api`; Apache 2.0, for phone calls). RNNoise is optional because it drags in matplotlib and OpenCV.

## Not done (and why)

- **Real phone call**: tested offline (`tests/test_phone.py`) and with real SIP calls through the gateway
  (`gateway/test_call.py`), not yet from CUBE. Transfer back to Cisco agents (SIP REFER) is not built.
- **Edge TTS** (the brain's free dev voice): Pipecat has no Edge service; this engine always uses Sarvam Bulbul.
- **Phrase audio cache**: fixed phrases are synthesised each time (Sarvam WebSocket TTS starts in ~0.3 s).
- **Speculative replies** (Pipecat's eager end of turn): possible with the link's `cancel`, not built.
