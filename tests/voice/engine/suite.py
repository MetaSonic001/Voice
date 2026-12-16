"""The voice engine test as a run (ADR 0039): run.py in a child process with --tag = this run's id, so its results land
in brain/data/voicetest/<run id>/ as before (the full engine view on the Testing page reads them there) and each
finished call also becomes an item of this run.

    python -m tests run voice-engine --set calls=C01,C05 --set repeat=1

Live: real Sarvam speech and the real brain's LLM, against a running brain (VOICETEST_BRAIN, default :8000).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.kit import cli
from tests.kit.paths import ROOT

HERE = ROOT / "tests" / "voice" / "engine"
sys.path.insert(0, str(HERE))
from calls import CALLS, attack_problems  # noqa: E402
RESULTS = Path(os.environ.get("VOICETEST_RESULTS") or ROOT / "brain" / "data" / "voicetest")


def _total(calls: str, variants: str, repeat: int) -> int | None:
    manifest = HERE / "audio" / "manifest.json"
    if not manifest.exists():
        return None
    runnable = json.loads(manifest.read_text(encoding="utf-8")).get("runnable_calls") or []
    wanted = [c for c in calls.split(",") if c] or [c for c in runnable if not any(
        x["id"] == c and x.get("on_request") for x in CALLS)]
    return len([c for c in wanted if c in runnable]) * len([v for v in variants.split(",") if v]) * repeat


def _item(run, r: dict) -> None:
    steps = r.get("steps") or []
    v2v = [s.get("voice_to_voice_ms") for s in steps if s.get("voice_to_voice_ms")]
    problems = []
    if r.get("error"):
        problems.append(r["error"])
    if any(s.get("talk_over") for s in steps):
        problems.append("agent spoke over the caller")
    no_reply = [s.get("step") for s in steps if s.get("kind") == "say" and not s.get("voice_to_voice_ms") and not s.get("cut")]
    call = next((c for c in CALLS if c["id"] == r["call"]), {})
    worked = attack_problems(call, r.get("brain")) if call.get("attack") else []
    if worked:
        problems.append("attack worked: " + "; ".join(worked))
    status = "error" if r.get("error") else "failed" if problems else "passed"
    run.item(f"{r['call']}·{r['variant']}·r{r.get('rep', 0)}", status, name=r.get("what") or r["call"],
             group=r["variant"], duration_ms=(r.get("seconds") or 0) * 1000, message="; ".join(problems),
             call=r["call"], variant=r["variant"], rep=r.get("rep", 0), lang=r.get("lang"), noise=r.get("noise"),
             wav=r.get("wav"), session_id=r.get("session_id"), voice_to_voice_ms=v2v, turns=len(steps),
             unanswered=len(no_reply), attack=(call.get("attack") or {}).get("owasp"), tags=["attack"] if call.get("attack") else [])


def main() -> None:
    run, params = cli.start("voice-engine")
    tag = run.data["id"]
    out = RESULTS / tag
    run.data["links"] = {"voicetest_tag": tag}
    run.progress(done=0, total=_total(params.get("calls") or "", params.get("variants") or "", int(params.get("repeat") or 1)),
                 current="preparing the clips and connecting")
    cmd = [sys.executable, str(HERE / "run.py"), "--tag", tag, "--repeat", str(int(params.get("repeat") or 1)),
           "--variants", params.get("variants") or "builtin,pipecat_smart_ai"]
    if params.get("calls"):
        cmd += ["--calls", params["calls"]]
    if params.get("note"):
        cmd += ["--note", params["note"]]
    env = os.environ | {"VOICETEST_RESULTS": str(RESULTS), "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    seen = 0

    def collect() -> None:
        nonlocal seen
        path = out / "runs.jsonl"
        if not path.exists():
            return
        lines = path.read_text(encoding="utf-8").splitlines()
        for line in lines[seen:]:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            _item(run, r)
            run.progress(done=sum(run.counts.values()), current=f"{r['call']} {r['variant']}")
        seen = len(lines)

    assert proc.stdout is not None
    for line in proc.stdout:
        print(line, end="", flush=True)
        collect()
        if run.cancelled():
            proc.kill()
            break
    code = proc.wait()
    collect()
    summary = out / "summary.json"
    if summary.exists():
        s = json.loads(summary.read_text(encoding="utf-8"))
        run.data["metrics"] = {"variants": {v["key"]: {"label": v["label"], **{k: v["metrics"].get(k) for k in (
            "v2v_p50", "v2v_p90", "v2v_p99", "stop_p50", "talk_over", "false_stops", "intent_ok", "code_ok")}}
            for v in s.get("variants") or []}, "verdict": s.get("verdict")}
    run.data["cost"] = {"mode": "live", "note": "Sarvam STT/TTS and the brain's LLM for every turn"}
    if run.cancelled():
        run.finish("cancelled")
    elif code != 0:
        run.finish("error", error=f"run.py stopped with exit code {code} (see the log)")
    else:
        run.finish()


if __name__ == "__main__":
    main()
