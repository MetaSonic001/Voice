"""The turn-taking bench as a run (ADR 0039): run_bench.py in a child process, one item per scenario.

    python -m tests run turntaking --set engine=pipecat [--set groups=ABG]

Free: real Silero VAD and Smart Turn on recorded speech, a perfect recogniser, a scripted brain, tone "speech".
Needs the scenario audio (tests/voice/turntaking/audio; make it once with make_audio.py).
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys

from tests.kit import cli
from tests.kit.paths import ROOT

HERE = ROOT / "tests" / "voice" / "turntaking"
GROUPS = {"A": "Complete question: end of turn", "B": "Pause inside a question (one turn)",
          "C": "Backchannel while the agent talks (keep talking)", "D": "Real interruption (stop fast)",
          "E": "Noise while the agent talks (keep talking)", "F": "Noise while listening (no turn)",
          "G": "Question with noise under it"}


def _count(groups: str) -> int:
    sys.path.insert(0, str(HERE))
    from scenarios import build

    return len([s for s in build() if s.group in groups])


def run_suite() -> None:
    run, params = cli.start("turntaking")
    groups = "".join(g for g in (params.get("groups") or "ABCDEFG").upper() if g in GROUPS) or "ABCDEFG"
    engine = params.get("engine") or "pipecat"
    if not (HERE / "audio" / "manifest.json").exists():
        run.finish("error", error="No scenario audio: run `python tests/voice/turntaking/make_audio.py` once first.")
        return
    run.progress(done=0, total=_count(groups), current="starting the engine")
    cmd = [sys.executable, str(HERE / "run_bench.py"), engine, "--groups", groups]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    done, rows = 0, []
    assert proc.stdout is not None
    for line in proc.stdout:
        print(line, end="", flush=True)
        if not line.startswith("{"):
            continue
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if "id" not in r or "ok" not in r:
            continue
        rows.append(r)
        done += 1
        details = {k: r[k] for k in ("questions", "endpoint_s", "stopped", "ducked", "stop_after_s", "split", "answered_new")
                   if k in r}
        why = ""
        if not r["ok"]:
            if r["group"] in "ABGF":
                why = f"heard as {r.get('questions')}"
            else:
                why = "stopped the agent" if r.get("stopped") else "did not stop the agent"
        run.item(r["id"], "passed" if r["ok"] else "failed", name=r.get("note") or r["id"],
                 group=f"{r['group']}. {GROUPS.get(r['group'], '')}", message=why, **details)
        run.progress(done=done, current=r["id"])
        if run.cancelled():
            proc.kill()
            break
    code = proc.wait()

    def p(values, q):
        values = sorted(values)
        return round(values[min(len(values) - 1, int(q * len(values)))] * 1000) if values else None

    by_group = {}
    for g in groups:
        g_rows = [r for r in rows if r["group"] == g]
        if g_rows:
            by_group[g] = {"ok": sum(r["ok"] for r in g_rows), "n": len(g_rows), "name": GROUPS[g]}
    ends = [r["endpoint_s"] for r in rows if r.get("endpoint_s") is not None]
    stops = [r["stop_after_s"] for r in rows if r["group"] == "D" and r.get("stop_after_s") is not None]
    run.data["metrics"] = {"engine": engine, "scenarios": len(rows), "ok": sum(r["ok"] for r in rows),
                           "by_group": by_group, "end_of_turn_ms_p50": p(ends, 0.5), "end_of_turn_ms_p90": p(ends, 0.9),
                           "end_of_turn_ms_mean": round(statistics.mean(ends) * 1000) if ends else None,
                           "stop_ms_p50": p(stops, 0.5), "stop_ms_p90": p(stops, 0.9)}
    run.data["cost"] = {"mode": "free", "live_llm_calls": 0}
    if run.cancelled():
        run.finish("cancelled")
    elif code != 0 and not rows:
        run.finish("error", error=f"the bench stopped with exit code {code} (see the log)")
    else:
        run.finish("passed")  # a measurement: the page compares runs; scenario misses show per item


if __name__ == "__main__":
    run_suite()
