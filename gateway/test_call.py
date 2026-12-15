"""A real phone call through the gateway, without a softphone or CUBE: the gateway dials itself.

    brain\\.venv\\Scripts\\python gateway\\test_call.py                 call as demo caller Ravi (9000000101)
    brain\\.venv\\Scripts\\python gateway\\test_call.py --from 9000000105 --digits 123456 --seconds 20
    brain\\.venv\\Scripts\\python gateway\\test_call.py --say voicetest\\audio\\clips\\en_min_balance.wav --save reply.wav --seconds 30
    docker compose run --rm --no-deps -v "${PWD}/gateway:/gateway" -w /gateway brain python test_call.py   (Docker)

What happens, step by step (each is printed):
  1. a temporary outbound trunk "au-loopback-test" pointing at the gateway's own SIP port (--via);
  2. this script joins a test room "tester-..." and LiveKit SIP places a SIP call from it to that port, with the
     caller ID given by --from: real SIP signalling and RTP audio, the same handling as CUBE's calls;
  3. the inbound trunk accepts it (Docker's network, 172.16.0.0/12, must be in CUBE_ADDRESSES), the dispatch rule makes a
     room "call-...", the gateway sends the webhook, the brain's Pipecat engine joins and greets;
  4. the agent's voice comes back over SIP into the test room: the script measures how many seconds of it it heard;
  5. optionally it speaks a clip into the call (--say, a 16 kHz mono WAV): it crosses the SIP leg as 8 kHz G.711, as a
     real caller's voice does, and the agent answers it; and it presses keys (--digits) as RFC 4733 DTMF;
  6. with --save it writes what came back over SIP (the greeting, the answer) to a WAV file: listen to it to hear the
     agent as a phone caller hears it (8 kHz G.711 band, played back at 16 kHz);
  7. it hangs up and removes the temporary trunk.

Needs the gateway up (docker compose up -d), setup_trunk.py run once, and the brain (with its Pipecat engine) running
with LIVEKIT_URL / LIVEKIT_API_KEY / LIVEKIT_API_SECRET. Settings come from gateway/.env.
"""

import argparse
import asyncio
import secrets
import time
import wave
from datetime import timedelta

import numpy as np
from livekit import api, rtc

from setup_trunk import settings

TEST_TRUNK = "au-loopback-test"


async def main() -> None:
    ap = argparse.ArgumentParser(description="A loopback phone call through the gateway")
    ap.add_argument("--from", dest="caller", default="9000000101", help="the caller ID the call presents")
    ap.add_argument("--to", default="1800", help="the number dialled")
    ap.add_argument("--via", default="au-voice-gateway-sip-1:5060",
                    help="where the gateway sends the test call: its own SIP container on Docker's network (default; "
                         "Docker Desktop can't reliably loop a container's UDP back to itself through GATEWAY_IP). On a "
                         "Linux server with host networking use GATEWAY_IP:5060")
    ap.add_argument("--digits", default="", help="keys to press after the greeting, e.g. 123456 (sent as DTMF)")
    ap.add_argument("--seconds", type=float, default=15, help="how long to stay on the line")
    ap.add_argument("--say", default="", help="a 16 kHz mono WAV to speak into the call after the greeting")
    ap.add_argument("--save", default="", help="write the agent audio that came back over SIP to this WAV file")
    args = ap.parse_args()

    s = settings()
    key, secret, ip = s["LIVEKIT_API_KEY"], s["LIVEKIT_API_SECRET"], s["GATEWAY_IP"]
    ws = s.get("LIVEKIT_URL", "ws://127.0.0.1:7880").replace("http://", "ws://", 1).replace("https://", "wss://", 1)
    http = ws.replace("ws://", "http://", 1).replace("wss://", "https://", 1)
    room_name = f"tester-{secrets.token_hex(3)}"

    async with api.LiveKitAPI(http, key, secret) as lk:
        for t in (await lk.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())).items:
            if t.name == TEST_TRUNK:
                await lk.sip.delete_trunk(api.DeleteSIPTrunkRequest(sip_trunk_id=t.sip_trunk_id))
        trunk = await lk.sip.create_outbound_trunk(api.CreateSIPOutboundTrunkRequest(trunk=api.SIPOutboundTrunkInfo(
            name=TEST_TRUNK, address=args.via, numbers=[f"+91{args.caller}"],
            transport=api.SIPTransport.SIP_TRANSPORT_UDP)))
        print(f"1. test trunk {trunk.sip_trunk_id} -> sip:{args.to}@{args.via} as +91{args.caller}")

        room = rtc.Room()
        heard: list[tuple[float, float]] = []  # (when, seconds) of loud agent audio, per frame
        keys_at: list[float] = []
        started = time.monotonic()
        first_audio: list[float] = []
        saved = bytearray()  # everything heard over SIP, 16 kHz mono (--save)

        async def listen(track: rtc.Track) -> None:
            async for ev in rtc.AudioStream(track, sample_rate=16000, num_channels=1):
                saved.extend(bytes(ev.frame.data))
                x = np.frombuffer(ev.frame.data, dtype=np.int16).astype(np.float64)
                if len(x) and np.sqrt((x ** 2).mean()) > 300:
                    heard.append((time.monotonic() - started, ev.frame.samples_per_channel / ev.frame.sample_rate))
                    if not first_audio:
                        first_audio.append(time.monotonic() - started)

        @room.on("track_subscribed")
        def _on_track(track, publication, participant):
            if track.kind == rtc.TrackKind.KIND_AUDIO and participant.identity == "phone":  # only what came over SIP
                asyncio.ensure_future(listen(track))

        token = (api.AccessToken(key, secret).with_identity("tester").with_ttl(timedelta(minutes=10))
                 .with_grants(api.VideoGrants(room_join=True, room=room_name)).to_jwt())
        await room.connect(ws, token)
        print(f"2. joined {room_name}; dialling...")
        try:
            sip = await lk.sip.create_sip_participant(api.CreateSIPParticipantRequest(
                sip_trunk_id=trunk.sip_trunk_id, sip_call_to=args.to, room_name=room_name,
                participant_identity="phone", wait_until_answered=True), timeout=30)
            print(f"3. answered (call {sip.sip_call_id}); listening for the agent...")
            await asyncio.sleep(min(args.seconds, 12))
            said = await say(room, args.say) if args.say else 0.0
            if args.digits:
                keys_at.append(time.monotonic() - started)
                for d in args.digits:
                    await room.local_participant.publish_dtmf(code=int(d) if d.isdigit() else 11, digit=d)
                    await asyncio.sleep(0.25)
                print(f"5. pressed {len(args.digits)} keys as DTMF")
            await asyncio.sleep(max(0.0, args.seconds - 12 - said))
        finally:
            await room.disconnect()
            await lk.room.delete_room(api.DeleteRoomRequest(room=room_name))
            await lk.sip.delete_trunk(api.DeleteSIPTrunkRequest(sip_trunk_id=trunk.sip_trunk_id))
            print("6. hung up, test trunk removed")
    if args.save:
        with wave.open(args.save, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(bytes(saved))
        print(f"   saved what came back over SIP to {args.save} ({len(saved) / 32000:.1f} s)")
    total = sum(d for _, d in heard)
    print(f"4. agent audio heard: {total:.1f} s" + (f", first after {first_audio[0]:.1f} s" if first_audio else ""))
    if keys_at:  # the brain answers a keypad code out loud ("verified", "that code is wrong", "no code waiting")
        after = sum(d for t, d in heard if t > keys_at[0] + 1.0)
        print(f"   agent audio after the keys: {after:.1f} s" + (" (the code reached the agent)" if after > 0.5 else
                                                              " (no reply to the keys: check DTMF, README.md)"))
    print("PASS: the agent answered the phone call" if total > 1.0 else "FAIL: no agent audio came back (README.md)")


async def say(room: rtc.Room, path: str) -> float:
    """Speak a 16 kHz mono 16-bit WAV into the call, in real time, 20 ms at a time. LiveKit SIP sends it over the SIP
    leg as G.711, so the agent hears it exactly as it would hear a caller's phone. Returns its length in seconds."""
    with wave.open(path) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
            raise SystemExit(f"--say needs a 16 kHz mono 16-bit WAV (voicetest/audio/clips/*.wav); {path} is not")
        pcm = w.readframes(w.getnframes())
    source = rtc.AudioSource(16000, 1)
    track = rtc.LocalAudioTrack.create_audio_track("caller-voice", source)
    await room.local_participant.publish_track(track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
    step = 320 * 2  # 20 ms
    for i in range(0, len(pcm), step):
        chunk = pcm[i:i + step].ljust(step, b"\0")
        await source.capture_frame(rtc.AudioFrame(chunk, 16000, 1, 320))
    await source.wait_for_playout()
    seconds = len(pcm) / 32000
    print(f"   said {path} ({seconds:.1f} s) into the call")
    return seconds


if __name__ == "__main__":
    asyncio.run(main())
