"""Run the bench scenarios through one voice engine, in real time, and save the scored results.

    brain/.venv/Scripts/python tests/voice/turntaking/run_bench.py builtin
    brain/.venv/Scripts/python tests/voice/turntaking/run_bench.py pipecat --turn smart_turn --barge classify [--filter none]

Each engine runs in its own Python environment (they can't share one: Pipecat needs protobuf < 7, the brain pins 7).
Both get: real Silero VAD on real speech, the same perfect recogniser (scenarios.oracle, 150 ms "STT time"), the
same scripted brain (0.3 s think, fixed sentences) and the same tone "TTS" (100 ms a word). Results: bench/results/.
"""

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]  # the repository
sys.path.insert(0, str(HERE))
from scenarios import RATE, build, oracle, render, score  # noqa: E402

STT_DELAY = 0.15
THINK = 0.3


def filtered(s, pcm, flt: str):
    """--filter offline:<name>: the scenario's audio as cleaned by filter_offline.py (same timeline)."""
    if not flt.startswith("offline:"):
        return pcm
    path = HERE / "audio_filtered" / flt.split(":", 1)[1] / f"{s.id}.wav"
    if not path.exists():
        return pcm
    import wave
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def agent_segments(times: list[float], gap: float = 0.45) -> list[tuple[float, float]]:
    """Stretches of agent audio: (first, last) chunk times, split where it was silent for `gap`."""
    segs = []
    for t in sorted(times):
        if segs and t - segs[-1][1] <= gap:
            segs[-1][1] = t
        else:
            segs.append([t, t])
    return [(a, b) for a, b in segs]


def stopped_at(s, times: list[float], asked: list[float], marks: dict) -> float | None:
    """When the first answer's audio stopped, if it stopped well before its natural end (an interruption)."""
    if not asked:
        return None
    words = sum(len(x.split()) for x in s.answer)
    natural = words * 0.1  # both fake TTSs: 100 ms a word, sentences back to back
    segs = [x for x in agent_segments(times) if x[1] > asked[0]]
    if not segs:
        return None
    start = segs[0][0]
    played_until = start
    for a, b in segs:
        if a - played_until > 0.8:  # a new answer started later
            break
        played_until = b
    if played_until < start + natural - 0.8 and played_until > marks["say_starts"][-1]:
        return played_until
    return None


# ───────── built-in engine (brain venv) ─────────

async def run_builtin(scenarios, out: list, flt: str = "none"):
    sys.path.insert(0, str(ROOT / "brain"))
    sys.path.insert(0, str(ROOT))  # tests.kit
    from app.config import Settings
    from app.domain import Transcript
    from app.services.conversation import Reply, TurnEvent
    from app.voice.phrases import PhraseCache
    from app.voice.providers import SileroVAD
    from app.voice.session import VoiceSession
    from tests.kit.fakes import FakeTTS

    for s in scenarios:
        pcm, lines, marks = render(s)
        pcm = filtered(s, pcm, flt)
        hear = oracle(lines)
        t0 = [0.0]

        def clock():
            return time.monotonic() - t0[0]

        class STT:
            name = "oracle"

            async def transcribe(self, audio: bytes, rate: int):
                end = clock()
                start = end - len(audio) / 2 / rate
                await asyncio.sleep(STT_DELAY)
                text = hear(start, end)
                return Transcript(text, "en", 0.0 if text else 0.95, round(STT_DELAY * 1000))

        asked, questions = [], []

        class Brain:
            async def turn(self, question, session_id, extra_timings=None):
                asked.append(clock())
                questions.append(question)
                yield TurnEvent("understood", "en", "general")
                await asyncio.sleep(THINK)
                for x in s.answer:
                    yield TurnEvent("sentence", "en", "general", x, x)
                yield TurnEvent("done", reply=Reply("t", session_id, "answered", "general", "en", "", ""))

            async def verify(self, *a):
                return {}, "", "en"

            async def handoff_timeout(self, *a):
                return ""

        events, played = [], []
        lead = 0.2

        async def send_json(e):
            events.append({**e, "at": clock()})

        async def send_audio(b):
            if np.frombuffer(b, dtype=np.int16).any():
                played.append(clock() + lead)

        settings = Settings(audio_rate=RATE, playback_lead_ms=int(lead * 1000), no_input_s=60)
        tts = FakeTTS(RATE)
        session = VoiceSession(brain=Brain(), stt=STT(), tts=tts, vad=SileroVAD(RATE), phrases=PhraseCache(tts),
                               settings=settings, send_json=send_json, send_audio=send_audio, session_id="bench")
        await session.start(greet=False)
        t0[0] = time.monotonic()
        step = 320 * 2
        for n, i in enumerate(range(0, len(pcm.tobytes()), step)):
            session.feed(pcm.tobytes()[i:i + step])
            await asyncio.sleep(max(0.0, t0[0] + (n + 1) * 0.02 - time.monotonic()))
        await session.close()
        ducked = any(e.get("type") == "speech_started" and e.get("barge_in") for e in events)
        r = score(s, questions, stopped_at(s, played, asked, marks), ducked, asked, marks)
        r["events"] = [e for e in events if e["type"] in ("barge_in_check", "speech_ignored", "interrupted")]
        r["raw"] = {"asked": [round(x, 3) for x in asked], "agent_audio": [[round(a, 3), round(b, 3)] for a, b in agent_segments(played)]}
        out.append(r)
        print(json.dumps({k: v for k, v in r.items() if k not in ("events", "raw")}, ensure_ascii=False), flush=True)


# ───────── Pipecat engine (pipecat venv) ─────────

async def run_pipecat(scenarios, out: list, turn: str, barge: str, flt: str, st_stop: int = 0):
    sys.path.insert(0, str(ROOT / "brain"))
    sys.path.insert(0, str(ROOT))  # tests.kit
    from pipecat_agent import logs
    from pipecat_agent.config import load
    from pipecat_agent.pipeline import make_filter
    from pipecat_agent.testing import FakeLink, PipecatHarness, ScriptSTT

    logs.setup("ERROR")
    for s in scenarios:
        pcm, lines, marks = render(s)
        pcm = filtered(s, pcm, flt)
        live_filter = "none" if flt.startswith("offline:") else flt
        settings = load(turn_mode=turn, barge_in=barge, noise_filter=live_filter, no_input_s=60.0, stt_provider="groq",
                        smart_turn_stop_ms=st_stop)
        link = FakeLink(think_s=THINK, default=s.answer)
        asked = []
        original = link.turn

        async def turn_logged(text, timings=None, turn_id=None, _orig=original):
            asked.append(h.clock())
            async for e in _orig(text, timings, turn_id):
                yield e

        link.turn = turn_logged
        h = PipecatHarness(settings, link=link, audio_filter=make_filter(settings))
        h.stt = ScriptSTT(oracle(lines), h.clock, delay_s=STT_DELAY)
        await h.start()
        await h.feed(pcm.tobytes())
        played = [t - h.t0 for t, _ in h.transport.output().played]
        events = list(h.messages)
        await h.stop()
        ducked = any(e.get("type") == "speech_started" and e.get("barge_in") for e in events)
        r = score(s, link.questions, stopped_at(s, played, asked, marks), ducked, asked, marks)
        r["events"] = [e for e in events if e["type"] in ("barge_in_check", "speech_ignored", "interrupted")]
        r["raw"] = {"asked": [round(x, 3) for x in asked], "agent_audio": [[round(a, 3), round(b, 3)] for a, b in agent_segments(played)]}
        out.append(r)
        print(json.dumps({k: v for k, v in r.items() if k not in ("events", "raw")}, ensure_ascii=False), flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("engine", choices=["builtin", "pipecat"])
    p.add_argument("--turn", default="smart_turn")
    p.add_argument("--barge", default="classify")
    p.add_argument("--filter", default="none")
    p.add_argument("--groups", default="ABCDEFG")
    p.add_argument("--only", default="")
    p.add_argument("--st-stop", type=int, default=0, help="Smart Turn fallback in ms (0 = INCOMPLETE_WAIT_MS)")
    a = p.parse_args()
    scenarios = [s for s in build() if s.group in a.groups and a.only in s.id]
    out: list = []
    started = time.time()
    if a.engine == "builtin":
        asyncio.run(run_builtin(scenarios, out, a.filter))
        name = f"builtin_{a.filter.replace(':', '-')}"
    else:
        asyncio.run(run_pipecat(scenarios, out, a.turn, a.barge, a.filter, a.st_stop))
        name = f"pipecat_{a.turn}{a.st_stop or ''}_{a.barge}_{a.filter.replace(':', '-')}"
    (HERE / "results").mkdir(exist_ok=True)
    path = HERE / "results" / f"bench_{name}_{a.groups}.json"
    path.write_text(json.dumps({"engine": name, "minutes": round((time.time() - started) / 60, 1), "results": out},
                               indent=1, ensure_ascii=False), encoding="utf-8")
    print("saved", path)


if __name__ == "__main__":
    main()
