"""Runs one suite as a child process, keeps its output in log.txt, and makes sure the run record ends in a final
state (ADR 0039). Also the worker that runs what the Testing page queued.

Each suite is a module started as `python -m <module> --run-dir <dir> --params '<json>'`; the module writes its own
items and gates through tests.kit.runrecord. pytest suites go through tests.kit.pytest_suite. A `cancel` file next
to run.json stops the child (the page's Stop button).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from tests.kit import runrecord, suites
from tests.kit.runrecord import RESULTS, ROOT

MODULES = {
    "unit": "tests.kit.pytest_suite", "integration": "tests.kit.pytest_suite", "security": "tests.kit.pytest_suite",
    "resilience": "tests.kit.pytest_suite",
    "conversation": "tests.conversation.packs_run", "golden": "tests.conversation.golden", "retrieval": "tests.conversation.retrieval",
    "turntaking": "tests.voice.turntaking.suite", "voice-engine": "tests.voice.engine.suite", "load": "tests.load.run",
}
FINAL = {"passed", "failed", "error", "cancelled"}


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _kill(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":  # the child's own children too (pytest, a voice call)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()


def run(suite_id: str, params: dict | None = None, run_id: str | None = None, trigger: str = "cli",
        echo: bool = True) -> dict:
    """Run a suite to the end. Returns the final run.json."""
    suite = suites.get(suite_id)
    params = suites.clean_params(suite, params)
    run_dir = RESULTS / (run_id or runrecord.new_id(suite_id))
    run_dir.mkdir(parents=True, exist_ok=True)
    if not (run_dir / "run.json").exists():
        runrecord.mark_queued(suite_id, suite["title"], params, trigger, run_dir)  # the page sees it at once
    env = os.environ | {"RUN_DIR": str(run_dir), "RUN_SUITE": suite_id, "RUN_TITLE": suite["title"],
                        "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "brain"), os.environ.get("PYTHONPATH", "")]),
                        "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    cmd = [sys.executable, "-m", MODULES[suite_id], "--run-dir", str(run_dir), "--suite", suite_id,
           "--params", json.dumps(params)]
    log = (run_dir / "log.txt").open("w", encoding="utf-8")
    log.write(f"$ {' '.join(cmd[:3])} ... ({suite_id}, {json.dumps(params)})\n")
    log.flush()
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    cancelled = False

    def watch_cancel():
        nonlocal cancelled
        while proc.poll() is None:
            if (run_dir / "cancel").exists():
                cancelled = True
                _kill(proc)
                return
            time.sleep(1)

    threading.Thread(target=watch_cancel, daemon=True).start()
    assert proc.stdout is not None
    for line in proc.stdout:
        log.write(line)
        log.flush()
        if echo:
            print(line, end="", flush=True)
    code = proc.wait()
    log.close()
    data = _read(run_dir / "run.json")
    if cancelled:
        data.update({"status": "cancelled", "finished": runrecord.now()})
    elif data.get("status") not in FINAL:  # the child died before it could finish its record
        tail = (run_dir / "log.txt").read_text(encoding="utf-8", errors="replace")[-3000:]
        data.update({"status": "error", "finished": runrecord.now(), "error": f"exit code {code}\n{tail}"})
    else:
        return data
    data.setdefault("suite", suite_id)
    (run_dir / "run.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def worker(poll_s: float = 2.0) -> None:
    """Runs queued runs (written by the brain's POST /api/v1/testing/runs), oldest first, one at a time."""
    print(f"test runner: watching {RESULTS} for queued runs (Ctrl+C to stop)", flush=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    from tests.kit import catalogue

    catalogue.build()
    while True:
        queued = []
        for f in RESULTS.glob("*/run.json"):
            d = _read(f)
            if d.get("status") == "queued":
                queued.append((d.get("created") or "", f.parent.name, d))
        if not queued:
            time.sleep(poll_s)
            continue
        _, run_id, d = sorted(queued)[0]
        if (RESULTS / run_id / "cancel").exists():
            d.update({"status": "cancelled", "finished": runrecord.now()})
            (RESULTS / run_id / "run.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
            continue
        print(f"\n=== {run_id} ({d.get('suite')}) ===", flush=True)
        try:
            if d.get("suite") == "catalogue":
                catalogue.build()
                d.update({"status": "passed", "finished": runrecord.now()})
                (RESULTS / run_id / "run.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
                continue
            result = run(d["suite"], d.get("params"), run_id=run_id, trigger=d.get("trigger", "ui"), echo=False)
            print(f"=== {run_id}: {result.get('status')} {result.get('summary', {})}", flush=True)
        except Exception as e:  # a bad request must not stop the worker
            d.update({"status": "error", "finished": runrecord.now(), "error": str(e)})
            (RESULTS / run_id / "run.json").write_text(json.dumps(d, indent=1), encoding="utf-8")
            print(f"=== {run_id}: error {e}", flush=True)
