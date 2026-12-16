"""One run of one suite, on disk: what the Testing page reads (ADR 0039).

    <results>/<run_id>/run.json     the run: suite, status, progress, totals, gates, metrics, cost
    <results>/<run_id>/items.jsonl  one line per test or test item: id, name, group, status, duration, message, details
    <results>/<run_id>/log.txt      everything the run printed

<results> is TESTRUNS_DIR, by default brain/data/testruns (the brain serves it). Standard library only. Writes are
atomic (temp file, then rename), so the page never reads half a file.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # the repository
RESULTS = Path(os.environ.get("TESTRUNS_DIR") or ROOT / "brain" / "data" / "testruns")
STATUSES = ("queued", "running", "passed", "failed", "error", "cancelled", "skipped")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(suite: str) -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{suite}"


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    # Windows refuses the replace while another process (the brain serving /testing) has the file open: retry briefly
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def git_info() -> dict:
    """The code the run tested: commit and whether there were uncommitted changes (empty when git is missing)."""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT, capture_output=True,
                                    text=True, timeout=10).stdout.strip())
        return {"commit": commit, "dirty": dirty} if commit else {}
    except (OSError, subprocess.SubprocessError):
        return {}


class Run:
    """The record of one run. Create it, update progress while it runs, add items, then finish it."""

    def __init__(self, suite: str, title: str, params: dict | None = None, run_id: str | None = None,
                 trigger: str = "cli", results: Path | None = None):
        self.dir = (results or RESULTS) / (run_id or new_id(suite))
        self.dir.mkdir(parents=True, exist_ok=True)
        existing = self._read()
        self.data: dict = existing or {"id": self.dir.name, "suite": suite, "title": title, "status": "queued",
                                       "params": params or {}, "trigger": trigger, "created": now()}
        self.data.update({"suite": suite, "title": title, "params": params or self.data.get("params") or {},
                          "status": "running", "started": now(), "host": platform.node(), "git": git_info(),
                          "progress": {"done": 0, "total": None, "current": ""},
                          "summary": {}, "gates": [], "metrics": {}, "cost": {}, "links": {}})
        self.data.pop("finished", None)
        self.items_path = self.dir / "items.jsonl"
        self.items_path.write_text("", encoding="utf-8")
        self.counts = {"passed": 0, "failed": 0, "skipped": 0, "error": 0}
        self.save()

    @property
    def id(self) -> str:
        return self.dir.name

    def _read(self) -> dict | None:
        try:
            return json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save(self) -> None:
        _write(self.dir / "run.json", self.data)

    def cancelled(self) -> bool:
        """The page asked to stop this run (a `cancel` file next to run.json)."""
        return (self.dir / "cancel").exists()

    def progress(self, done: int | None = None, total: int | None = None, current: str | None = None) -> None:
        p = self.data["progress"]
        if done is not None:
            p["done"] = done
        if total is not None:
            p["total"] = total
        if current is not None:
            p["current"] = current[:200]
        try:
            self.save()
        except OSError:
            pass  # a missed progress update must not stop the run; the next one or finish() writes it

    def item(self, id: str, status: str, name: str = "", group: str = "", duration_ms: float | None = None,
             message: str = "", **details) -> None:
        """One test or test item. status: passed | failed | skipped | error."""
        status = status if status in self.counts else "error"
        self.counts[status] += 1
        row = {"id": id, "name": name or id, "group": group, "status": status,
               "duration_ms": round(duration_ms, 1) if duration_ms is not None else None, "message": message[:4000]}
        if details:
            row["details"] = details
        with self.items_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        self.data["summary"] = self.counts | {"total": sum(self.counts.values())}

    def gate(self, name: str, value, target: str, ok: bool, note: str = "") -> None:
        """A number the run must meet, e.g. 'False actions executed' = 0."""
        self.data["gates"].append({"name": name, "value": value, "target": target, "ok": bool(ok), "note": note})

    def finish(self, status: str | None = None, error: str = "") -> dict:
        c = self.counts
        if status is None:
            failed = c["failed"] or c["error"] or any(not g["ok"] for g in self.data["gates"])
            # nothing judged (every item not cached or not run): not a pass, say so
            nothing = not (c["passed"] or c["failed"] or c["error"]) and c["skipped"]
            status = "failed" if failed else "skipped" if nothing else "passed"
        self.data.update({"status": status, "finished": now(), "summary": c | {"total": sum(c.values())}})
        if error:
            self.data["error"] = error[:4000]
        started = datetime.fromisoformat(self.data["started"])
        self.data["summary"]["seconds"] = round((datetime.now(timezone.utc) - started).total_seconds(), 1)
        self.save()
        return self.data


def mark_queued(suite: str, title: str, params: dict, trigger: str, folder: Path | None = None) -> dict:
    """A run before a runner picks it up (the brain writes the same file when the page asks for a run)."""
    folder = folder or RESULTS / new_id(suite)
    folder.mkdir(parents=True, exist_ok=True)
    data = {"id": folder.name, "suite": suite, "title": title, "status": "queued", "params": params, "trigger": trigger,
            "created": now(), "progress": {"done": 0, "total": None, "current": "waiting for the test runner"}}
    _write(folder / "run.json", data)
    return data
