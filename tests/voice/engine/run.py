"""Replay the recorded test calls into the three voice set-ups and record what a caller would hear.

    python tests/voice/engine/run.py                          every runnable call, all three variants, once
    python tests/voice/engine/run.py --repeat 3 --calls C01,C02  chosen calls, three times each
    python tests/voice/engine/run.py --variants builtin,pipecat_smart  only some variants

The variants (VARIANTS below) differ only in how a turn is detected; all use Sarvam's realtime STT socket (saaras:v4),
Sarvam's Bulbul WebSocket TTS and the same brain (and so the same LLM):
    builtin         the brain's own engine: Silero + our rules            (STT_PROVIDER=sarvam_realtime, TTS_PROVIDER=sarvam_ws)
    pipecat_smart   Pipecat: Silero + Smart Turn v3, our call manners on top
    pipecat_sarvam  Pipecat: Sarvam's own VAD ends turns, our call manners on top (Silero only as a sensor)
    pipecat_smart_ai_phone  the chosen Pipecat set-up with both directions through a simulated phone line: 16 kHz ->
                    8 kHz G.711 -> 16 kHz (phone_line.py), as a Cisco CUBE call reaches us. Not a set-up to choose:
                    it shows what phone audio does to the same set-up (--phone-codec pcma | pcmu)
Every clip, noise bed and caller is the same for all three.
Everything is timed on THIS script's clock, the same way for both engines (the engines' own numbers are kept too, but
they start their clocks at different points). The built-in engine is reached over its WebSocket exactly as the Test
console does; Pipecat over real WebRTC, with aiortc acting as the browser.

Each run writes <results>/<tag>/: runs.jsonl (one line per call), wav/ (stereo: left = caller as sent, right = agent
as heard), meta.json, summary.json and report.md. <results> is VOICETEST_RESULTS, by default brain/data/voicetest, where
the brain serves it to the UI's /voicetest page. The clips are prepared first if audio/manifest.json is missing.

Needs: aiortc, av, aiohttp, websockets, numpy (all in the Pipecat venv and image). API_KEY (the brain's) is read from
the environment if set; never printed.
"""

import argparse
import asyncio
import fractions
import json
import os
import re
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from calls import CALLS, CLIPS  # noqa: E402

HERE = Path(__file__).resolve().parent
AUDIO = HERE / "audio"
RESULTS = Path(os.environ.get("VOICETEST_RESULTS") or HERE.parents[2] / "brain" / "data" / "voicetest")

# What is compared. Only the turn detection differs; the speech sockets, the voice and the brain are the same.
VARIANTS = {
    "builtin": {"engine": "builtin", "label": "Built-in: Silero + our rules"},
    # The set-up calls use since 22 Dec: Smart Turn and our word rule ("...and", "I want to")
    "pipecat_smart": {"engine": "pipecat", "label": "Pipecat: Silero + Smart Turn v3",
                      "modes": {"turn_mode": "smart_turn", "barge_in": "classify", "stt_provider": "sarvam",
                                "noise_filter": "none", "turn_completion": "off"}},
    # optional (--variants), v1 only: Smart Turn, and the brain says whether the caller finished. Chosen on 13 Dec (pick-1,
    # c01-fix), dropped on 22 Dec: the Vaani engine never makes that check. Removed
    # after that decision: Sarvam VAD (P50 +600-800 ms), a 1.2 s Smart Turn fallback (talked over pauses) and Pipecat
    # without our rules (no faster). Their past runs still show on the page.
    "pipecat_smart_ai": {"engine": "pipecat", "label": "Pipecat: Smart Turn v3 + the brain says when finished",
                         "modes": {"turn_mode": "smart_turn", "barge_in": "classify", "stt_provider": "sarvam",
                                   "noise_filter": "none", "turn_completion": "llm"}},
    # optional (--variants): the same set-up, but the caller is on a phone line. Real phone calls reach Pipecat through
    # LiveKit as 16 kHz audio that was 8 kHz G.711 on the line; this puts the clips (and the agent's voice the caller
    # hears) through the same loss, so the two rows on the page differ only by the line.
    "pipecat_smart_ai_phone": {"engine": "pipecat", "label": "Pipecat: chosen set-up, over a phone line (8 kHz G.711)",
                               "line": "pcma",
                               "modes": {"turn_mode": "smart_turn", "barge_in": "classify", "stt_provider": "sarvam",
                                         "noise_filter": "none", "turn_completion": "llm"}},
}
DEFAULT_VARIANTS = ("builtin", "pipecat_smart")
RATE, FRAME = 16000, 320  # 20 ms frames at 16 kHz
LOUD = 200  # agent audio above this peak (about -44 dBFS) counts as "audible"
SILENT_GAP_S = 0.4  # a stop in the agent's audio at least this long counts as "went quiet"


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


class Caller:
    """The caller's side: plays clips (with an optional noise bed under the whole call), and keeps the timeline of what
    it heard. Every time is time.monotonic()."""

    def __init__(self, clips: dict[str, np.ndarray], noise: np.ndarray | None, snr_db: float | None,
                 line: str | None = None):
        self.clips, self.queue = clips, []
        # a phone line (pcma | pcmu): one per direction for this call only, so no filter state is shared between calls
        self.line_out = self.line_in = None
        if line:
            from phone_line import PhoneLine
            self.line_out, self.line_in = PhoneLine(line), PhoneLine(line)
        self.noise, self.noise_pos = noise, 0
        self.noise_gain = 10 ** (-(snr_db or 0) / 20) if noise is not None else 0.0  # clips and noise are levelled alike
        self.t0 = 0.0
        self.sent: list[np.ndarray] = []  # caller frames, 20 ms each, from t0
        self.sent_at: list[float] = []  # when each of them actually left (the recording is laid out by these times)
        self._agent_end = 0.0  # where the agent audio heard so far ends (a burst of packets still plays one after another)
        self.marks: dict[int, tuple[float, float]] = {}  # say id -> (first frame sent, last frame sent)
        self.events: list[dict] = []
        self.loud: list[float] = []  # times the agent was audible (one entry per 20 ms frame), in time order
        self.agent: list[tuple[float, np.ndarray]] = []  # (time heard, 16 kHz samples) for the recording
        self._say_id = 0
        self.end_by = ""  # what ended the last wait for a reply: "engine" (turn_metrics) or "silence" (the fallback)

    # ── speaking ──
    def say(self, name: str) -> int:
        self._say_id += 1
        self.queue.append([self._say_id, self.clips[name].copy(), None])
        return self._say_id

    def next_frame(self) -> np.ndarray:
        now = time.monotonic()
        frame = np.zeros(FRAME, np.float64)
        if self.queue:
            item = self.queue[0]
            if item[2] is None:
                item[2] = now
            frame[: min(FRAME, len(item[1]))] = item[1][:FRAME]
            item[1] = item[1][FRAME:]
            if len(item[1]) == 0:
                self.queue.pop(0)
                self.marks[item[0]] = (item[2], now + FRAME / RATE)  # its last sample leaves with this frame
        if self.noise is not None:
            seg = np.take(self.noise, range(self.noise_pos, self.noise_pos + FRAME), mode="wrap")
            self.noise_pos = (self.noise_pos + FRAME) % len(self.noise)
            frame += seg * self.noise_gain
        out = np.clip(frame, -32767, 32767).astype(np.int16)
        if self.line_out:  # what the caller's phone puts on the line, as the engine will receive it
            out = self.line_out.process(out)
        self.sent.append(out)
        self.sent_at.append(now)
        return out

    async def said(self, say_id: int) -> tuple[float, float]:
        while say_id not in self.marks:
            await asyncio.sleep(0.01)
        return self.marks[say_id]

    # ── hearing ──
    def heard(self, t: float, samples: np.ndarray) -> None:
        # Packets can arrive in bursts (network jitter, a busy CPU): a phone plays them one after another, never on top of
        # each other, so each frame starts where the previous one ended if that is later than its arrival.
        if self.line_in:  # the agent's voice as it reaches the caller's phone
            samples = self.line_in.process(samples)
        t = max(t, self._agent_end)
        self._agent_end = t + len(samples) / RATE
        self.agent.append((t, samples))
        for i in range(0, len(samples), FRAME):
            if np.abs(samples[i: i + FRAME]).max(initial=0) > LOUD:
                self.loud.append(t + i / RATE)

    def drop_after(self, t: float) -> None:
        """The built-in engine said "clear": the page drops agent audio it had buffered but not played."""
        self.loud = [x for x in self.loud if x <= t]
        self._agent_end = min(self._agent_end, t)
        kept = []
        for at, s in self.agent:
            if at <= t:
                kept.append((at, s[: max(0, int((t - at) * RATE))]))
        self.agent = kept

    def first_loud_after(self, t: float, until: float | None = None) -> float | None:
        now = time.monotonic() if until is None else until
        for x in self.loud:
            if t < x <= now:
                return x
        return None

    def loud_between(self, a: float, b: float) -> list[float]:
        return [x for x in self.loud if a < x <= b]

    def quiet_for(self, s: float) -> bool:
        now = time.monotonic()
        if any(x > now for x in self.loud[-50:]):  # audio already sent but not yet played (built-in buffer)
            return False
        return not self.loud or now - max((x for x in self.loud if x <= now), default=0) >= s

    def event_after(self, kind: str, t: float, **match) -> dict | None:
        for e in self.events:
            if e["at"] >= t and e.get("type") == kind and all(e.get(k) == v for k, v in match.items()):
                return e
        return None

    async def wait_for(self, cond, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            await asyncio.sleep(0.02)
        return False

    async def wait_reply_end(self, since: float, timeout: float = 45, expect_reply: bool = True) -> float:
        """Until the reply has been heard to the end, so the next clip never speaks into it.

        Both engines send turn_metrics only after the whole reply has PLAYED (Pipecat: after its "bot stopped speaking",
        plus 0.3 s so a gap between sentences is not the end; built-in: after its player is empty). reply_done is not
        enough: it comes when the reply's TEXT is ready, seconds before the last sentence is heard, and a reply's own
        pauses (between sentences, or while the search and LLM work after an opener) are often over a second, so
        "reply_done + 1 s of quiet" made the caller talk over the answer. A short quiet check follows the event: the
        audio arrives a little after it. A reply that never sends turn_metrics (it was cut off, or an error) falls back
        to reply_done + quiet (5 s of quiet after reply_done, rather than waiting out the timeout). self.end_by says
        which one ended the wait."""
        played = lambda: any(self.event_after(k, since) for k in ("turn_metrics", "handoff", "end"))  # noqa: E731

        def fallback() -> bool:  # 5 s of quiet counted from reply_done, not from the greeting or an earlier reply:
            # Pipecat sends reply_done BEFORE its audio starts, when the agent has often been quiet for over 5 s already
            # (13 Dec: the next clip then started with the reply, the caller cut it off, and both clips became one turn)
            done = self.event_after("reply_done", since)
            return bool(done) and time.monotonic() - done["at"] >= 5.0 and self.quiet_for(5.0)

        if expect_reply and await self.wait_for(lambda: played() or fallback(), timeout):
            if played():
                await self.wait_for(lambda: self.quiet_for(0.5), 5)
                self.end_by = "engine"
            else:
                self.end_by = "silence"
            return time.monotonic()
        await self.wait_for(lambda: self.event_after("reply_done", since) or self.event_after("handoff", since),
                            timeout if not expect_reply else 1)
        await self.wait_for(lambda: self.quiet_for(1.0), 12)
        self.end_by = "silence"
        return time.monotonic()


# ───────── the engines ─────────

def _key() -> str:
    return os.environ.get("API_KEY", "")


async def pipecat_call(base: str, call: dict, caller: Caller, modes: dict, play):
    import aiohttp
    from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription
    from av import AudioFrame, AudioResampler

    class Mic(MediaStreamTrack):
        kind = "audio"

        def __init__(self):
            super().__init__()
            self.start, self.n = None, 0

        async def recv(self):
            if self.start is None:
                self.start = caller.t0 = time.monotonic()
            await asyncio.sleep(max(0, self.start + self.n * FRAME / RATE - time.monotonic()))
            frame = AudioFrame.from_ndarray(caller.next_frame().reshape(1, -1), format="s16", layout="mono")
            frame.sample_rate, frame.pts, frame.time_base = RATE, self.n * FRAME, fractions.Fraction(1, RATE)
            self.n += 1
            return frame

    pc = RTCPeerConnection()
    pc.addTrack(Mic())
    dc = pc.createDataChannel("events")
    dc.on("message", lambda m: caller.events.append({**json.loads(m), "at": time.monotonic()}) if m != "pong" else None)
    tasks: list[asyncio.Task] = []

    @pc.on("track")
    def on_track(track):
        resampler = AudioResampler(format="s16", layout="mono", rate=RATE)

        async def listen():
            while True:
                try:
                    frame = await track.recv()
                except Exception:
                    return
                t = time.monotonic()
                for r in resampler.resample(frame):
                    caller.heard(t, r.to_ndarray().reshape(-1).astype(np.int16))
        tasks.append(asyncio.ensure_future(listen()))

    await pc.setLocalDescription(await pc.createOffer())
    while pc.iceGatheringState != "complete":
        await asyncio.sleep(0.05)
    headers = {"x-api-key": _key()} if _key() else {}
    async with aiohttp.ClientSession() as http:
        async with http.post(f"{base}/offer", headers=headers, json={
                "sdp": pc.localDescription.sdp, "type": "offer",
                "request_data": {"caller_number": call["caller"], "language": call["lang"], "modes": modes}}) as r:
            answer = await r.json()
    if "sdp" not in answer:
        raise RuntimeError(f"pipecat refused the call: {answer}")
    await pc.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))

    async def ping():
        while pc.connectionState != "closed":
            if dc.readyState == "open":
                dc.send("ping")
            await asyncio.sleep(1)
    tasks.append(asyncio.ensure_future(ping()))

    def code(c: str):
        dc.send(json.dumps({"type": "otp", "code": c}))

    try:
        await caller.wait_for(lambda: dc.readyState == "open", 15)
        return answer.get("session_id"), await play(caller, code), answer.get("modes")
    finally:
        if dc.readyState == "open":
            dc.send(json.dumps({"type": "end"}))
        await asyncio.sleep(0.5)
        await pc.close()
        for t in tasks:
            t.cancel()


async def builtin_call(base: str, call: dict, caller: Caller, play):
    import websockets

    url = base.replace("http://", "ws://").replace("https://", "wss://") + "/api/v1/voice/stream"
    ws = await websockets.connect(url, max_size=2 ** 22, additional_headers={"x-api-key": _key()} if _key() else None)
    await ws.send(json.dumps({"type": "start", "caller_number": call["caller"], "language": call["lang"], "greet": True}))
    rate = {"v": RATE}
    play_end = {"t": 0.0}  # the page's player: audio plays as it arrives, after what is already queued

    async def mic():
        caller.t0 = start = time.monotonic()
        n = 0
        while True:
            await asyncio.sleep(max(0, start + n * FRAME / RATE - time.monotonic()))
            await ws.send(caller.next_frame().tobytes())
            n += 1

    async def listen():
        async for m in ws:
            now = time.monotonic()
            if isinstance(m, bytes):
                x = np.frombuffer(m, dtype=np.int16)
                if rate["v"] != RATE:
                    x = np.interp(np.arange(0, len(x), rate["v"] / RATE), np.arange(len(x)), x).astype(np.int16)
                at = max(now, play_end["t"])
                play_end["t"] = at + len(x) / RATE
                caller.heard(at, x)
            else:
                e = json.loads(m)
                if e.get("type") == "ready":
                    rate["v"] = int(e.get("sample_rate") or RATE)
                if e.get("type") == "clear":
                    caller.drop_after(now)
                    play_end["t"] = now
                caller.events.append({**e, "at": now})

    tasks = [asyncio.ensure_future(mic()), asyncio.ensure_future(listen())]
    try:
        await caller.wait_for(lambda: caller.event_after("ready", 0), 15)
        ready = caller.event_after("ready", 0) or {}

        def code(c: str):
            asyncio.ensure_future(ws.send(json.dumps({"type": "otp", "code": c})))

        return ready.get("session_id"), await play(caller, code), None
    finally:
        try:
            await ws.send(json.dumps({"type": "stop"}))
            await asyncio.sleep(0.3)
        finally:
            for t in tasks:
                t.cancel()
            await ws.close()


# ───────── one call, the same steps for both engines ─────────

def make_play(call: dict):
    async def play(caller: Caller, code) -> list[dict]:
        rows: list[dict] = []
        # the greeting: wait until the engine says it has been played (phrase_played). Silence alone is not enough: a
        # greeting spoken sentence by sentence can pause over a second between sentences, and the first clip then
        # starts over its second half. An engine without the event: loud, then 1.2 s of quiet, as before.
        greeted = lambda: any(e.get("type") == "phrase_played" and e.get("phrase") == "greeting"  # noqa: E731
                              for e in caller.events)
        if await caller.wait_for(greeted, 40):
            await caller.wait_for(lambda: caller.quiet_for(0.5), 5)
        else:
            await caller.wait_for(lambda: caller.loud, 15)
            await caller.wait_for(lambda: caller.quiet_for(1.2), 30)
        for i, step in enumerate(call["steps"]):
            if step.get("code"):
                rows.append(await keypad(caller, code, i))
            else:
                rows.append(await say(caller, step, i))
                if step.get("expect") == "human":
                    await asyncio.sleep(2)  # hold music follows: nothing more to measure
                    break
        return rows
    return play


async def say(caller: Caller, step: dict, i: int) -> dict:
    name = step["say"]
    sid = caller.say(name)
    started, said_end = await caller.said(sid)
    row = {"step": i, "kind": "say", "clip": name, "lang": CLIPS[name][0], "expect": step.get("expect"),
           "one_turn": bool(step.get("one_turn")), "clip_s": round(said_end - started, 2),
           "at_s": round(started - caller.t0, 2)}  # where this turn starts in the call's recording
    # talk-over: the agent was audible while the caller was still saying the clip (it took a pause for the end)
    row["talk_over"] = bool(caller.loud_between(started + 0.3, said_end))
    cut = step.get("cut")
    if not cut:
        end = await caller.wait_reply_end(started)
        row.update(turn_timeline(caller, started, said_end, end))
        row["reply_end_by"] = caller.end_by
        return row
    # ── say, then cut in while the agent answers ──
    await caller.wait_for(lambda: caller.first_loud_after(said_end), 30)
    onset = caller.first_loud_after(said_end)
    row.update(turn_timeline(caller, started, said_end, None))
    if onset is None:
        row["cut"] = {"clip": cut["clip"], "skipped": "the agent never answered"}
        return row
    await asyncio.sleep(max(0.0, onset + cut["after"] - time.monotonic()))
    cid = caller.say(cut["clip"])
    c_start, c_end = await caller.said(cid)
    await asyncio.sleep(2.0)
    interrupted = caller.event_after("interrupted", c_start)
    loud = caller.loud_between(c_start, time.monotonic())
    stopped_at = None
    prev = c_start
    for x in loud + [time.monotonic() + 1]:
        if x - prev >= SILENT_GAP_S:
            stopped_at = prev
            break
        prev = x
    out = {"clip": cut["clip"], "should_stop": cut["should_stop"], "after_s": cut["after"],
           "interrupted_event": bool(interrupted), "checks": [e.get("verdict") for e in caller.events
                                                              if e["at"] >= c_start and e.get("type") == "barge_in_check"],
           # agent audio stopped: the last audible frame before a 0.4 s silence, counted from when the caller cut in
           "audio_stop_ms": round((stopped_at - c_start) * 1000) if stopped_at is not None else None,
           "kept_talking_after_cut": bool(caller.loud_between(c_end + 0.3, c_end + 1.5)),
           "agent_was_talking": bool(caller.loud_between(c_start - 0.3, c_start))}
    reply_done_before = caller.event_after("reply_done", started)
    out["reply_finished_before_cut"] = bool(reply_done_before and reply_done_before["at"] < c_start)
    if cut.get("expect"):  # a new question: the answer to it
        end = await caller.wait_reply_end(c_start)
        tl = turn_timeline(caller, c_start, c_end, end)
        out.update({"expect": cut["expect"], **{f"new_{k}": v for k, v in tl.items()}})
    else:  # a reply that was rightly stopped sends no turn_metrics: wait on its quiet instead
        end = await caller.wait_reply_end(started if not cut["should_stop"] else c_start,
                                          expect_reply=not cut["should_stop"])
    out["reply_end_by"] = caller.end_by
    row["cut"] = out
    row["reply_trace"] = row.get("reply_trace") or next(
        (e.get("trace_id") for e in caller.events if e.get("type") == "reply_done" and said_end <= e["at"] <= c_start), None)
    row["reply_gaps"] = None if cut["should_stop"] else gaps(caller, onset, end)  # a wanted stop is not a gap
    return row


async def keypad(caller: Caller, code, i: int) -> dict:
    row = {"step": i, "kind": "code"}
    sms = None
    for e in reversed(caller.events):
        if e.get("type") == "auth" and e.get("simulated_sms"):
            sms = e["simulated_sms"]
            break
    m = re.search(r"\b(\d{6})\b", sms or "")
    if not m:
        row["error"] = "no keypad code was asked for"
        return row
    t = time.monotonic()
    row["at_s"] = round(t - caller.t0, 2)
    code(m.group(1))
    end = await caller.wait_reply_end(t)
    row["reply_end_by"] = caller.end_by
    onset = caller.first_loud_after(t, end)
    auth = caller.event_after("auth", t) or {}
    row.update({"auth": auth.get("status"), "code_to_voice_ms": round((onset - t) * 1000) if onset else None,
                "reply_gaps": gaps(caller, onset, end) if onset else None})
    return row


def turn_timeline(caller: Caller, started: float, said_end: float, end: float | None) -> dict:
    """Caller stops speaking -> the engine has the words (user event) -> the brain's first sentence (agent_text) ->
    the first audio the caller hears."""
    users = [e for e in caller.events if e.get("type") == "user" and started <= e["at"] <= (end or time.monotonic())]
    onset = caller.first_loud_after(said_end, end)
    first_user = users[0] if users else None
    text_ev = next((e for e in caller.events if e.get("type") == "agent_text" and not e.get("phrase")
                    and first_user and e["at"] >= first_user["at"]), None)
    metrics = next((e for e in caller.events if e.get("type") == "turn_metrics" and e["at"] >= said_end), {})
    out = {"heard_as": [u.get("text") for u in users], "user_turns": len(users),
           "voice_to_voice_ms": round((onset - said_end) * 1000) if onset else None,
           "to_words_ms": round((first_user["at"] - said_end) * 1000) if first_user else None,
           "words_to_first_sentence_ms": round((text_ev["at"] - first_user["at"]) * 1000) if text_ev and first_user else None,
           "first_sentence_to_audio_ms": round((onset - text_ev["at"]) * 1000) if onset and text_ev else None,
           "reply_trace": next((e.get("trace_id") for e in caller.events if e.get("type") == "reply_done"
                                and e["at"] >= said_end), None),
           # everything the engine timed for this turn, incl. Pipecat's end-of-turn detail: Smart Turn's verdict
           # (smart_turn, smart_turn_prob, smart_turn_at_ms), its silence fallback (smart_turn_fallback_ms), the final
           # words (stt_final_ms) and our "...and" wait (held)
           "engine_own": {k: v for k, v in metrics.items() if k not in ("type", "t", "at")}}
    if end is not None and onset:
        out["reply_gaps"] = gaps(caller, onset, end)
    return out


def gaps(caller: Caller, onset: float | None, end: float) -> dict | None:
    """Stops inside the agent's reply: count of silences of 0.4 s or more, and the longest one."""
    if onset is None:
        return None
    loud = caller.loud_between(onset - 0.001, end)
    d = np.diff(loud) if len(loud) > 1 else np.array([])
    long = d[d >= SILENT_GAP_S]
    return {"talk_s": round(len(loud) * FRAME / RATE, 2), "gaps_400ms": int(len(long)),
            "longest_gap_ms": round(float(d.max()) * 1000) if len(d) else 0}


# ───────── running and saving ─────────

def save_wav(path: Path, caller: Caller) -> None:
    """Both sides on one clock (time since t0). The caller's frames go where they were really sent, not by their count:
    if the sender fell behind (a busy CPU) and caught up, counting them would pull the caller earlier than the agent
    and show overlaps and gaps that never happened."""
    end = max([at + len(f) / RATE for at, f in zip(caller.sent_at, caller.sent)] +
              [at + len(s) / RATE for at, s in caller.agent] + [caller.t0])
    size = max(0, int((end - caller.t0) * RATE))
    left = np.zeros(size, np.int32)
    pos = 0
    for at, frame in zip(caller.sent_at, caller.sent):
        k = max(pos, int((at - caller.t0) * RATE))  # never on top of the previous frame
        seg = frame[: max(0, size - k)]
        left[k: k + len(seg)] += seg
        pos = k + len(frame)
    left = np.clip(left, -32767, 32767).astype(np.int16)
    right = np.zeros(len(left) + RATE * 5, np.int32)
    for at, s in caller.agent:
        k = int((at - caller.t0) * RATE)
        if 0 <= k < len(right):
            seg = s[: len(right) - k]
            right[k: k + len(seg)] += seg
    right = np.clip(right[: len(left)], -32767, 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.stack([left, right], axis=1).tobytes())


async def fetch_record(brain: str, session_id: str | None) -> dict | None:
    if not session_id:
        return None
    import aiohttp

    headers = {"x-api-key": _key()} if _key() else {}
    await asyncio.sleep(2)  # voice timings and the review land just after the call ends
    async with aiohttp.ClientSession() as http:
        for _ in range(5):
            async with http.get(f"{brain}/api/v1/calls/{session_id}", headers=headers) as r:
                if r.status == 200:
                    rec = await r.json()
                    return {"turns": [{k: t.get(k) for k in ("id", "question", "intent", "outcome", "language", "total_ms",
                                                              "timings", "input", "journey", "route", "answer",
                                                              "bank_calls")}
                                      for t in rec.get("turns", [])]}
            await asyncio.sleep(2)
    return None


def parse_modes(text: str) -> dict:
    return dict(p.split("=", 1) for p in text.split(",") if "=" in p)


async def engine_info(brain: str, pipecat: str) -> dict:
    """What each engine says it runs (STT / TTS / modes), stored with the results so the page can show it."""
    import aiohttp

    out = {}
    headers = {"x-api-key": _key()} if _key() else {}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as http:
        for name, url in (("brain", f"{brain}/api/v1/voice/providers"), ("pipecat", f"{pipecat}/health")):
            try:
                async with http.get(url, headers=headers) as r:
                    out[name] = await r.json() if r.status == 200 else {"status": r.status}
            except Exception as e:
                out[name] = {"error": type(e).__name__}
    return out


def ensure_audio() -> None:
    """Prepare the clips on the first run, and again whenever a recording is newer than the prepared set."""
    manifest = AUDIO / "manifest.json"
    recordings = HERE / "recordings"
    newest = max((p.stat().st_mtime for p in recordings.iterdir() if p.is_file()), default=0) if recordings.is_dir() else 0
    if not manifest.exists() or newest > manifest.stat().st_mtime:
        print("preparing the clips from tests/voice/engine/recordings ...")
        import prepare

        prepare.main()


def write_summary(out: Path, meta: dict) -> None:
    """summary.json (per-variant numbers for the UI) and report.md, from runs.jsonl."""
    import report

    runs = report.load_dir(out)
    (out / "summary.json").write_text(json.dumps(report.build_summary(runs, meta), ensure_ascii=False, indent=1,
                                                 default=str), encoding="utf-8")
    (out / "report.md").write_text(report.markdown(runs, [out.name]), encoding="utf-8")


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--variants", default=",".join(DEFAULT_VARIANTS), help="any of " + ", ".join(VARIANTS))
    p.add_argument("--calls", default="", help="e.g. C01,C05 (default: every call whose clips exist)")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--brain", default=os.environ.get("VOICETEST_BRAIN", "http://127.0.0.1:8000"))
    p.add_argument("--pipecat", default=os.environ.get("VOICETEST_PIPECAT", "http://127.0.0.1:8000/api/v1/pipecat"))
    p.add_argument("--pipecat-modes", default="", help="extra Pipecat modes for every Pipecat variant, e.g. noise_filter=rnnoise")
    p.add_argument("--phone-codec", choices=("pcma", "pcmu"), default="",
                   help="G.711 law for the phone-line variant (default pcma, A-law, as Indian networks use)")
    p.add_argument("--tag", default="")
    p.add_argument("--note", default="", help="a line shown with the run on the page (what you changed)")
    a = p.parse_args()

    ensure_audio()
    manifest = json.loads((AUDIO / "manifest.json").read_text(encoding="utf-8"))
    clips = {n: read_wav(AUDIO / "clips" / f"{n}.wav") for n in manifest["clips"]}
    noises = {n: read_wav(AUDIO / "noise" / f"{n}.wav") for n in manifest["noise"]}
    on_request = {c["id"] for c in CALLS if c.get("on_request")}  # the spoken attacks: only when named
    wanted = [c for c in a.calls.split(",") if c] or [c for c in manifest["runnable_calls"] if c not in on_request]
    calls = [c for c in CALLS if c["id"] in wanted and c["id"] in manifest["runnable_calls"]]
    variants = [v for v in a.variants.split(",") if v]
    unknown = [v for v in variants if v not in VARIANTS]
    if unknown:
        raise SystemExit(f"unknown variant(s) {unknown}; choose from {list(VARIANTS)}")
    extra = parse_modes(a.pipecat_modes)
    tag = a.tag or time.strftime("%Y%m%d-%H%M%S")
    out = RESULTS / tag
    out.mkdir(parents=True, exist_ok=True)
    if a.phone_codec:
        for v in variants:
            if VARIANTS[v].get("line"):
                VARIANTS[v]["line"] = a.phone_codec
    meta = {"tag": tag, "variants": {v: {**VARIANTS[v], "modes": {**VARIANTS[v].get("modes", {}), **extra}
                                         if VARIANTS[v]["engine"] == "pipecat" else None} for v in variants},
            "repeat": a.repeat, "calls": [c["id"] for c in calls], "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "note": a.note[:300], "engines": await engine_info(a.brain, a.pipecat)}
    (out / "meta.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")
    print(f"{len(calls)} calls x {len(variants)} variants x {a.repeat} -> {out}")
    k = 0
    for rep in range(a.repeat):
        for call in calls:
            order = variants[k % len(variants):] + variants[:k % len(variants)]  # rotate who goes first: drift hits all alike
            k += 1
            for variant in order:
                v = meta["variants"][variant]
                noise = call.get("noise")
                caller = Caller(clips, noises.get(noise[0]) if noise else None, noise[1] if noise else None,
                                line=v.get("line"))
                t = time.monotonic()
                result = {"call": call["id"], "variant": variant, "engine": v["engine"], "rep": rep, "lang": call["lang"],
                          "what": call["what"], "noise": noise, "pipecat_modes": v["modes"], "line": v.get("line")}
                try:
                    if v["engine"] == "pipecat":
                        sid, steps, used = await pipecat_call(a.pipecat, call, caller, v["modes"], make_play(call))
                        result["pipecat_modes"] = used or v["modes"]
                    else:
                        sid, steps, _ = await builtin_call(a.brain, call, caller, make_play(call))
                    result.update(session_id=sid, steps=steps, brain=await fetch_record(a.brain, sid))
                except Exception as e:
                    result["error"] = f"{type(e).__name__}: {e}"
                result["seconds"] = round(time.monotonic() - t, 1)
                result["wav"] = f"{call['id']}_{variant}_r{rep}.wav"
                save_wav(out / "wav" / result["wav"], caller)
                with (out / "runs.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps(result, ensure_ascii=False) + "\n")
                v2v = [s.get("voice_to_voice_ms") for s in result.get("steps", []) if s.get("voice_to_voice_ms")]
                print(f"  {call['id']} {variant:15} rep {rep}  {result['seconds']:5.1f} s  voice-to-voice {v2v}"
                      + (f"  ERROR {result['error']}" if "error" in result else ""))
                await asyncio.sleep(2)
            write_summary(out, meta)  # after every call, so the page shows progress
    meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (out / "meta.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")
    write_summary(out, meta)
    print(f"done: {out / 'report.md'}  (and the UI's /voicetest page)")


if __name__ == "__main__":
    asyncio.run(main())
