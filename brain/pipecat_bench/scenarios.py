"""The comparison bench's scenarios, shared by both engines (pure Python + numpy, no engine imports).

A scenario is a timeline of what the caller does (speak a clip, stay quiet), plus what the agent answers. Both
engines get the same audio in real time, the same perfect "speech-to-text" (it returns what the timeline says was
spoken in the window it is asked about) and the same scripted brain (0.3 s to think, then fixed sentences). So any
difference in the results comes from the voice layer alone: VAD, end of turn, barge-in, noise handling.

Groups (expected behaviour in brackets):
  A complete   one question, then silence            [one turn; how fast is the end of turn detected]
  B paused     a question with a pause inside it     [one turn with the whole question, not two]
  C backchan   "haan", "hmm", "ok" while agent talks [agent keeps talking]
  D interrupt  "ruko", "wait, what about..."         [agent stops quickly, the new question is answered]
  E noise_talk cough, door, clicks, TV while talking [agent keeps talking, ideally not even ducked]
  F noise_idle the same noises while it listens      [no turn at all]
  G noisy_q    a question with babble / pink noise under it at 10 and 5 dB SNR  [one turn, ended in time]
"""

import json
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

AUDIO = Path(__file__).resolve().parent / "audio"
RATE = 16000
QUESTION = "What is the minimum balance for a savings account?"
LONG_ANSWER = ["The minimum balance is ten thousand rupees for urban branches.",
               "For semi urban branches it is five thousand rupees, and for rural branches two thousand five hundred.",
               "If the balance stays lower, a small charge applies every quarter.",
               "The charge depends on how far below the minimum the balance goes, and it is shown in your statement.",
               "You can avoid it by keeping the average balance for the month at or above the minimum amount.",
               "You can also move to a zero balance account if that suits you better, and I can tell you about those.",
               "Would you like to know more about any of these accounts?"]  # ~11 s: an interruption lands mid-answer


def load(name: str) -> np.ndarray:
    with wave.open(str(AUDIO / f"{name}.wav")) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)


def manifest() -> dict:
    return json.loads((AUDIO / "manifest.json").read_text(encoding="utf-8"))


@dataclass
class Step:
    kind: str  # say | quiet
    ms: int
    clip: str = ""
    lines: list[tuple[float, float, str]] = field(default_factory=list)  # (start_s, end_s, words) inside the clip
    mix: str = ""  # a noise clip mixed under this one
    snr_db: float = 0.0


@dataclass
class Scenario:
    id: str
    group: str
    steps: list[Step]
    expect: dict
    answer: list[str] = field(default_factory=lambda: ["Ten thousand rupees."])
    note: str = ""


def say(clip: str, text: str, ms: int) -> Step:
    return Step("say", ms, clip, [(0.0, ms / 1000, text)])


def quiet(ms: int) -> Step:
    return Step("quiet", ms)


def build() -> list[Scenario]:
    m = manifest()
    out: list[Scenario] = []
    for c in m["complete"]:
        out.append(Scenario(f"A_{c['id']}", "A", [quiet(300), say(c["id"], c["text"], c["ms"]), quiet(3500)],
                            {"questions": [c["text"]]}))
    for p in m["paused"]:
        a = p["pause_at_ms"] / 1000
        b = a + p["pause_ms"] / 1000
        step = Step("say", p["ms"], p["id"], [(0.0, a, p["first"]), (b, p["ms"] / 1000, p["rest"])])
        out.append(Scenario(f"B_{p['id']}", "B", [quiet(300), step, quiet(4000)], {"questions": [p["text"]]},
                            note=f"{p['kind']}, pause {p['pause_ms']} ms"))
    q = next(c for c in m["complete"] if c["id"] == "q_en_minbal")
    ask = say(q["id"], q["text"], q["ms"])
    for group, items, expect in (("C", m["backchannel"], {"stopped": False}), ("D", m["interrupt"], {"stopped": True}),
                                 ("E", m["noise"], {"stopped": False})):
        for c in items:
            text = c["text"] if group != "E" else ""
            out.append(Scenario(f"{group}_{c['id']}", group,
                                [quiet(300), ask, quiet(2600), say(c["id"], text, c["ms"]), quiet(4500)],
                                expect, answer=LONG_ANSWER))
    for c in m["noise"]:
        out.append(Scenario(f"F_{c['id']}", "F", [quiet(500), say(c["id"], "", c["ms"]), quiet(2500)], {"questions": []}))
    for noise in ("n_babble", "n_pink"):
        for snr in (10, 5):
            for c in [x for x in m["complete"] if x["id"] in ("q_en_minbal", "q_en_fd", "q_hi_fd", "q_hx_balance")]:
                step = say(c["id"], c["text"], c["ms"])
                step.mix, step.snr_db = noise, snr
                out.append(Scenario(f"G_{c['id']}_{noise}_{snr}", "G", [quiet(300), step, quiet(3500)],
                                    {"questions": [c["text"]]}, note=f"{noise[2:]} at {snr} dB"))
    return out


def render(s: Scenario) -> tuple[np.ndarray, list[tuple[float, float, str]], dict]:
    """The scenario's caller audio (int16), the words on the timeline (start_s, end_s, text) and marks."""
    pcm, lines, marks, t = [], [], {}, 0.0
    rng = np.random.default_rng(11)
    for i, step in enumerate(s.steps):
        if step.kind == "quiet":
            a = np.zeros(int(RATE * step.ms / 1000), dtype=np.float32)
        else:
            a = load(step.clip)
            if step.mix:  # noise under the speech, continuing a while after it (a TV doesn't stop with the caller)
                n = load(step.mix)
                n = np.resize(n, len(a) + RATE * 2)
                gain = np.sqrt(np.mean(a ** 2) / (np.mean(n ** 2) + 1e-9) / (10 ** (step.snr_db / 10)))
                a = np.concatenate([a, np.zeros(RATE * 2, dtype=np.float32)]) + n * gain
                a += rng.normal(0, 1, len(a)).astype(np.float32)
            for (x, y, words) in step.lines:
                if words:
                    lines.append((t + x, t + y, words))
            marks.setdefault("say_starts", []).append(round(t, 3))
            marks.setdefault("say_ends", []).append(round(t + step.ms / 1000, 3))
        pcm.append(a)
        t += len(a) / RATE
    marks["total_s"] = round(t, 3)
    return np.clip(np.concatenate(pcm), -32768, 32767).astype(np.int16), lines, marks


def oracle(lines: list[tuple[float, float, str]]):
    """A perfect recogniser: the words spoken in [start, end] of the timeline (25% of a stretch must be inside)."""
    def heard(start: float, end: float) -> str:
        out = []
        for a, b, text in lines:
            overlap = min(b, end + 0.1) - max(a, start - 0.1)
            if overlap > 0.25 * (b - a):
                out.append(text)
        return " ".join(out)
    return heard


def score(s: Scenario, questions: list[str], stopped_at: float | None, ducked: bool, decided_at: list[float],
          marks: dict) -> dict:
    """Did the engine do what a person would want? Plus timings, all in seconds on the scenario clock."""
    r: dict = {"id": s.id, "group": s.group, "note": s.note, "questions": questions}
    if s.group in ("A", "B", "G", "F"):
        want = s.expect["questions"]
        r["ok"] = questions == want
        if s.group == "B":
            r["split"] = len(questions) > 1 or (questions and questions[0] != want[0])
        if questions and want and s.group != "F":
            end = marks["say_ends"][-1] if s.group != "G" else marks["say_ends"][-1]
            r["endpoint_s"] = round(decided_at[-1] - end, 3)
    else:
        start = marks["say_starts"][-1]
        stopped = stopped_at is not None and stopped_at > start
        r["stopped"], r["ducked"] = stopped, ducked
        r["ok"] = stopped == s.expect["stopped"]
        if stopped:
            r["stop_after_s"] = round(stopped_at - start, 3)
        if s.group == "D" and len(s.steps[-2].lines[0][2].split()) > 1:  # "ruko" alone: stop and listen; more: answer it
            r["answered_new"] = len(questions) >= 2
            r["ok"] = r["ok"] and r["answered_new"]
    return r
