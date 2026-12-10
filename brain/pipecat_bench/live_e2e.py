"""Live end-to-end calls on BOTH voice engines, with the real brain, LLM, Sarvam STT and TTS.

The same recorded caller clips are played into:
- the Pipecat engine, over real WebRTC (aiortc acts as the browser: Opus, jitter buffer, data channel), and
- the built-in engine, over its WebSocket (/api/v1/voice/stream), exactly as the Test console does.

Measured on the caller's side (this script's clock): end of the caller's speech -> first agent audio that arrives.
Also collected: each engine's own timings (end of turn, STT, voice-to-voice) and what it decided.

    brain/.venv/Scripts/python brain/pipecat_bench/live_e2e.py [--engine pipecat|builtin|both] [--modes smart_turn,classify]

Costs: every turn is real (LLM tokens, Sarvam minutes). The default script is 3 caller turns per engine.
"""

import argparse
import asyncio
import fractions
import json
import re
import time
import wave
from pathlib import Path

import numpy as np

AUDIO = Path(__file__).resolve().parent / "audio"
RESULTS = Path(__file__).resolve().parent / "results"
RATE = 16000
FRAME = 320  # 20 ms
CALLER = "9000000101"  # Ravi (mock bank)


def load(name: str) -> np.ndarray:
    with wave.open(str(AUDIO / f"{name}.wav")) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


class Caller:
    """The caller's side of a call: a queue of audio to say (silence otherwise), timing of what was heard back."""

    def __init__(self):
        self.queue: list[np.ndarray] = []
        self.said_end = 0.0  # when the last clip finished
        self.heard: list[float] = []  # times of agent audio frames (non-silent) received
        self.events: list[dict] = []

    def say(self, clip: np.ndarray) -> float:
        self.queue.append(clip.copy())
        return len(clip) / RATE

    def next_frame(self) -> np.ndarray:
        if not self.queue:
            return np.zeros(FRAME, dtype=np.int16)
        clip = self.queue[0]
        frame, self.queue[0] = clip[:FRAME], clip[FRAME:]
        if len(self.queue[0]) == 0:
            self.queue.pop(0)
            self.said_end = time.monotonic()
        return np.pad(frame, (0, FRAME - len(frame)))

    def first_audio_after(self, t: float) -> float | None:
        later = [h for h in self.heard if h > t]
        return later[0] - t if later else None

    async def wait_event(self, kind: str, after: int = 0, timeout: float = 30) -> dict | None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for e in self.events[after:]:
                if e.get("type") == kind:
                    return e
            await asyncio.sleep(0.05)
        return None

    async def wait_quiet(self, quiet_s: float = 1.5, timeout: float = 40) -> None:
        """Until the agent has been silent for quiet_s."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            last = self.heard[-1] if self.heard else 0
            if time.monotonic() - last > quiet_s and not self.queue:
                return
            await asyncio.sleep(0.1)


# ───────── Pipecat over WebRTC ─────────

async def pipecat_call(caller: Caller, modes: dict, script):
    import aiohttp
    from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
    from av import AudioFrame

    class Mic(MediaStreamTrack):
        kind = "audio"

        def __init__(self):
            super().__init__()
            self.start, self.n = None, 0

        async def recv(self):
            if self.start is None:
                self.start = time.monotonic()
            target = self.start + self.n * FRAME / RATE
            await asyncio.sleep(max(0, target - time.monotonic()))
            pcm = caller.next_frame()
            frame = AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate, frame.pts, frame.time_base = RATE, self.n * FRAME, fractions.Fraction(1, RATE)
            self.n += 1
            return frame

    pc = RTCPeerConnection()
    pc.addTrack(Mic())
    dc = pc.createDataChannel("events")
    dc.on("message", lambda m: caller.events.append({**json.loads(m), "at": time.monotonic()}) if m != "pong" else None)
    tasks = []

    @pc.on("track")
    def on_track(track):
        async def listen():
            while True:
                try:
                    frame = await track.recv()
                except Exception:
                    return
                if np.abs(frame.to_ndarray()).max() > 200:
                    caller.heard.append(time.monotonic())
        tasks.append(asyncio.ensure_future(listen()))

    await pc.setLocalDescription(await pc.createOffer())
    while pc.iceGatheringState != "complete":
        await asyncio.sleep(0.05)
    async with aiohttp.ClientSession() as http:
        async with http.post("http://127.0.0.1:8000/api/v1/pipecat/offer", json={
            "sdp": pc.localDescription.sdp, "type": "offer",
            "request_data": {"caller_number": CALLER, "language": "en", "modes": modes}}) as r:
            answer = await r.json()
    if "sdp" not in answer:
        raise RuntimeError(answer)
    await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))

    async def ping():
        while pc.connectionState != "closed":
            if dc.readyState == "open":
                dc.send("ping")
            await asyncio.sleep(1)
    tasks.append(asyncio.ensure_future(ping()))

    def code(c):
        dc.send(json.dumps({"type": "otp", "code": c}))

    try:
        return await script(caller, code, answer.get("session_id"))
    finally:
        if dc.readyState == "open":
            dc.send(json.dumps({"type": "end"}))
        await asyncio.sleep(0.5)
        await pc.close()
        for t in tasks:
            t.cancel()


# ───────── built-in engine over its WebSocket ─────────

async def builtin_call(caller: Caller, script):
    import websockets

    ws = await websockets.connect("ws://127.0.0.1:8000/api/v1/voice/stream", max_size=2**22)
    await ws.send(json.dumps({"type": "start", "caller_number": CALLER, "language": "en", "greet": True}))
    lead = 0.2  # the browser plays the agent's audio about this much after it arrives (playback_lead_ms)

    async def mic():
        start, n = time.monotonic(), 0
        while True:
            await asyncio.sleep(max(0, start + n * FRAME / RATE - time.monotonic()))
            await ws.send(caller.next_frame().tobytes())
            n += 1

    async def listen():
        async for m in ws:
            if isinstance(m, bytes):
                if np.abs(np.frombuffer(m, dtype=np.int16)).max() > 200:
                    caller.heard.append(time.monotonic() + 0)
            else:
                caller.events.append({**json.loads(m), "at": time.monotonic()})

    tasks = [asyncio.ensure_future(mic()), asyncio.ensure_future(listen())]
    ready = await caller.wait_event("ready", timeout=10)

    def code(c):
        asyncio.ensure_future(ws.send(json.dumps({"type": "otp", "code": c})))

    try:
        return await script(caller, code, (ready or {}).get("session_id"))
    finally:
        await ws.send(json.dumps({"type": "stop"}))
        await asyncio.sleep(0.3)
        for t in tasks:
            t.cancel()
        await ws.close()
        del lead


# ───────── the script: the same for both engines ─────────

async def script(caller: Caller, code, session_id):
    rows = []
    await caller.wait_quiet(1.2, timeout=20)  # the greeting

    async def turn(name: str, note: str):
        n = len(caller.events)
        caller.say(load(name))
        while caller.queue:
            await asyncio.sleep(0.02)
        said_end = caller.said_end
        await caller.wait_quiet(1.5)
        user = next((e for e in caller.events[n:] if e.get("type") == "user"), {})
        metrics = next((e for e in caller.events[n:] if e.get("type") == "turn_metrics"), {})
        auth = next((e for e in caller.events[n:] if e.get("type") == "auth"), None)
        rows.append({"clip": name, "note": note, "heard_as": user.get("text"),
                     "caller_side_first_audio_ms": round((caller.first_audio_after(said_end) or 0) * 1000),
                     "engine_metrics": {k: metrics.get(k) for k in ("endpoint_ms", "stt_ms", "voice_to_voice_ms", "first_audio_ms")}})
        return auth

    await turn("q_en_minbal", "KB question")
    auth = await turn("q_hx_balance", "personal (Hinglish): asks for the keypad code")
    sms = (auth or {}).get("simulated_sms") or ""
    m = re.search(r"(\d{6})", sms)
    if m:
        n = len(caller.events)
        t = time.monotonic()
        code(m.group(1))
        await caller.wait_quiet(1.5)
        ok = next((e for e in caller.events[n:] if e.get("type") == "auth"), {})
        rows.append({"clip": "keypad", "note": "code typed -> verified -> balance", "heard_as": ok.get("status"),
                     "caller_side_first_audio_ms": round((caller.first_audio_after(t) or 0) * 1000), "engine_metrics": {}})
    # interruption: ask, then cut in while the agent answers
    n = len(caller.events)
    caller.say(load("q_en_fd"))
    while caller.queue:
        await asyncio.sleep(0.02)
    first = None
    for _ in range(300):
        if caller.heard and caller.heard[-1] > caller.said_end:
            first = caller.heard[-1]
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(1.2)  # let the agent talk a little
    start = time.monotonic()
    caller.say(load("i_sorry"))
    await asyncio.sleep(0.05)
    # time until the agent goes quiet after the caller starts interrupting
    stopped = None
    for _ in range(200):
        await asyncio.sleep(0.05)
        recent = [h for h in caller.heard if h > time.monotonic() - 0.25]
        if time.monotonic() - start > 0.3 and not recent:
            stopped = time.monotonic() - start
            break
    await caller.wait_quiet(1.5)
    kinds = [e.get("type") for e in caller.events[n:]]
    rows.append({"clip": "q_en_fd + i_sorry", "note": "interrupt while the agent answers",
                 "heard_as": [e.get("text") for e in caller.events[n:] if e.get("type") == "user"],
                 "agent_stopped_after_ms": round(stopped * 1000) if stopped else None, "interrupted": "interrupted" in kinds,
                 "caller_side_first_audio_ms": None, "engine_metrics": {}})
    return {"session_id": session_id, "turns": rows, "events": [e for e in caller.events if e.get("type") in
                                                                 ("barge_in_check", "interrupted", "speech_ignored", "turn_metrics")]}


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--engine", default="both")
    p.add_argument("--modes", default="smart_turn,classify")
    a = p.parse_args()
    turn_mode, barge = a.modes.split(",")
    out = {}
    if a.engine in ("pipecat", "both"):
        out["pipecat"] = await pipecat_call(Caller(), {"turn_mode": turn_mode, "barge_in": barge, "noise_filter": "none",
                                                        "stt_provider": "sarvam"}, script)
    if a.engine in ("builtin", "both"):
        out["builtin"] = await builtin_call(Caller(), script)
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"live_e2e_{int(time.time())}.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    for engine, r in out.items():
        print(f"\n== {engine} (session {r['session_id']})")
        for row in r["turns"]:
            print(json.dumps(row, ensure_ascii=False))
    print("saved", path)


if __name__ == "__main__":
    asyncio.run(main())
