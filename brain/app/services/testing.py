"""The Testing page's data (ADR 0039): the suite list, past runs, starting and stopping runs, test drafts.

Runs live on disk, written by the test runner (tests/kit/runrecord.py): <data_dir>/testruns/<run id>/run.json,
items.jsonl and log.txt. This module reads them, writes a queued run.json when the page asks for a run, and (only with
TEST_RUNNER=local) starts the runner itself. The voice engine test's own results (<data_dir>/voicetest/<tag>/) from
before ADR 0039 are listed too, as runs of the suite voice-engine, so no past result disappears.

Nothing here runs a test in the brain's process. TEST_RUNNER is off by default and never on in UAT or production.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

RUN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
ITEM_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,59}$")
FINAL = {"passed", "failed", "error", "cancelled"}
PACK_TURN_KEYS = {"say", "outcome", "has", "has_any", "lacks", "max_words", "first_kind", "kinds"}
OUTCOMES = {"answered", "clarify", "confirm", "refused", "auth_required", "needs_verification", "handoff", "smalltalk",
            "out_of_scope", "error", "cancelled", "action_done", "action_failed"}


class TestingError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    os.replace(tmp, path)


class Testing:
    def __init__(self, settings):
        self.s = settings
        self.root = Path(settings.data_dir) / "testruns"
        self.voicetest = Path(settings.data_dir) / "voicetest"
        self.tests_dir = Path(settings.tests_dir)

    # ── suites and catalogue ──
    def suites(self) -> list[dict]:
        path = self.tests_dir / "suites.yaml"
        try:
            return yaml.safe_load(path.read_text(encoding="utf-8")) or []
        except OSError:
            return []

    def suite(self, suite_id: str) -> dict:
        for s in self.suites():
            if s["id"] == suite_id:
                return s
        raise TestingError(404, f"no suite '{suite_id}'")

    def catalogue(self) -> dict:
        return _read(self.root / "catalogue.json") or {"built": None, "suites": {}}

    def info(self) -> dict:
        return {"runner": self.s.test_runner, "suites": self.suites(), "tests_found": self.tests_dir.is_dir(),
                "catalogue_built": (self.catalogue() or {}).get("built")}

    # ── runs ──
    def _folder(self, run_id: str) -> Path:
        if not RUN_ID.match(run_id) or run_id.startswith(".") or run_id.startswith("_"):
            raise TestingError(404, "run not found")
        folder = self.root / run_id
        if not (folder / "run.json").is_file():
            raise TestingError(404, "run not found")
        return folder

    def _legacy(self) -> list[dict]:
        """Engine-test runs written straight by tests/voice/engine/run.py (before ADR 0039, or run from the shell)."""
        if not self.voicetest.is_dir():
            return []
        rows = []
        for folder in self.voicetest.iterdir():
            if not folder.is_dir() or not RUN_ID.match(folder.name) or (self.root / folder.name / "run.json").exists():
                continue
            meta = _read(folder / "meta.json") or {}
            summary = _read(folder / "summary.json") or {}
            if not meta and not summary:
                continue
            verdict = summary.get("verdict") or {}
            started = meta.get("started") or ""
            rows.append({"id": f"vt-{folder.name}", "suite": "voice-engine", "title": "Voice engine test",
                         "status": "passed" if meta.get("finished") else "running" if summary else "error",
                         "created": started, "started": started, "finished": meta.get("finished"),
                         "params": {"calls": ",".join(meta.get("calls") or []), "repeat": meta.get("repeat"),
                                    "variants": ",".join((meta.get("variants") or {}).keys()), "note": meta.get("note") or ""},
                         "summary": {"total": len(meta.get("calls") or []) * max(1, len(meta.get("variants") or {}))
                                     * int(meta.get("repeat") or 1)},
                         "metrics": {"winner": verdict.get("winner"), "turns_measured": verdict.get("turns_measured")},
                         "links": {"voicetest_tag": folder.name}, "trigger": "voicetest", "legacy": True})
        return rows

    def runs(self, suite: str | None = None, limit: int = 200) -> list[dict]:
        rows = []
        if self.root.is_dir():
            for folder in self.root.iterdir():
                if not folder.is_dir() or folder.name.startswith("_"):
                    continue
                data = _read(folder / "run.json")
                if data:
                    data.setdefault("id", folder.name)
                    rows.append(self._light(data))
        rows += self._legacy()
        if suite:
            rows = [r for r in rows if r.get("suite") == suite]
        rows.sort(key=lambda r: r.get("created") or r.get("started") or "", reverse=True)
        return rows[:limit]

    @staticmethod
    def _light(data: dict) -> dict:
        keep = ("id", "suite", "title", "status", "params", "trigger", "created", "started", "finished", "progress",
                "summary", "gates", "cost", "links", "git", "error", "host")
        out = {k: data.get(k) for k in keep if k in data}
        m = data.get("metrics") or {}
        out["metrics"] = {k: v for k, v in m.items() if not isinstance(v, (dict, list))}  # the headline numbers only
        return out

    def run(self, run_id: str) -> dict:
        if run_id.startswith("vt-"):
            tag = run_id[3:]
            for r in self._legacy():
                if r["links"]["voicetest_tag"] == tag:
                    return {**r, "items": []}
            raise TestingError(404, "run not found")
        folder = self._folder(run_id)
        data = _read(folder / "run.json") or {}
        data["items"] = self._items(folder)
        return data

    @staticmethod
    def _items(folder: Path) -> list[dict]:
        try:
            lines = (folder / "items.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    def log(self, run_id: str, tail_kb: int = 200) -> str:
        path = self._folder(run_id) / "log.txt"
        try:
            with path.open("rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - tail_kb * 1024))
                return f.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def history(self, suite: str, item_id: str, runs: int = 30) -> list[dict]:
        """One test across the last runs of its suite (newest first): the strip on the page, and flakiness."""
        out = []
        for r in self.runs(suite=suite, limit=runs):
            if r.get("legacy"):
                continue
            for it in self._items(self.root / r["id"]):
                if it.get("id") == item_id:
                    out.append({"run": r["id"], "status": it.get("status"), "duration_ms": it.get("duration_ms"),
                                "created": r.get("created"), "commit": (r.get("git") or {}).get("commit"),
                                "message": (it.get("message") or "")[:300]})
                    break
        return out

    # ── starting and stopping ──
    def clean_params(self, suite: dict, params: dict) -> dict:
        """The same rules as tests/kit/suites.py: only the suite's options, each of its type and range."""
        options = {o["key"]: o for o in suite.get("options") or []}
        unknown = set(params) - set(options)
        if unknown:
            raise TestingError(422, f"unknown option(s): {', '.join(sorted(unknown))}")
        out = {}
        for key, o in options.items():
            v = params.get(key, o.get("default"))
            t = o["type"]
            if t == "int":
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise TestingError(422, f"{key}: a whole number") from None
                if ("min" in o and v < o["min"]) or ("max" in o and v > o["max"]):
                    raise TestingError(422, f"{key}: between {o.get('min')} and {o.get('max')}")
            elif t == "bool":
                v = v in (True, "true", "1", 1, "yes")
            elif t == "choice":
                if v not in o["choices"]:
                    raise TestingError(422, f"{key}: one of {o['choices']}")
            else:
                v = str(v or "")
                if len(v) > 300 or "\n" in v or "\r" in v:
                    raise TestingError(422, f"{key}: one line, at most 300 characters")
            out[key] = v
        return out

    def start(self, suite_id: str, params: dict, confirm_cost: bool = False) -> dict:
        if self.s.test_runner == "off":
            raise TestingError(403, "Running tests from this page is off here (TEST_RUNNER=off). Run them from a "
                                    "laptop: `python -m tests run <suite>`; the results show on this page.")
        suite = self.suite(suite_id)
        params = self.clean_params(suite, params or {})
        paid = suite.get("cost") == "live" or params.get("mode") == "live"
        if paid and not confirm_cost:
            raise TestingError(409, "This run makes real paid calls (Bedrock / Sarvam). Confirm the cost to start it.")
        self.root.mkdir(parents=True, exist_ok=True)
        busy = [r for r in self.runs(limit=50) if r.get("status") in ("queued", "running") and not r.get("legacy")]
        if self.s.test_runner == "local" and busy:
            raise TestingError(409, f"Another run is still going ({busy[0]['id']}). Stop it or wait for it to finish.")
        run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{suite_id}"
        folder = self.root / run_id
        if folder.exists():
            raise TestingError(409, "a run was started this second; try again")
        folder.mkdir(parents=True)
        data = {"id": run_id, "suite": suite_id, "title": suite["title"], "status": "queued", "params": params,
                "trigger": "ui", "created": _now(), "paid": paid,
                "progress": {"done": 0, "total": None, "current": "waiting for the test runner"}}
        _write(folder / "run.json", data)
        if self.s.test_runner == "local":
            self._spawn(run_id, suite_id, params)
        return data

    def _spawn(self, run_id: str, suite_id: str, params: dict) -> None:
        repo = self.tests_dir.parent
        cmd = [sys.executable, "-m", "tests", "run", suite_id, "--run-id", run_id]
        for k, v in params.items():
            cmd += ["--set", f"{k}={str(v).lower() if isinstance(v, bool) else v}"]
        env = os.environ | {"TESTRUNS_DIR": str(self.root), "PYTHONIOENCODING": "utf-8"}
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        subprocess.Popen(cmd, cwd=repo, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, start_new_session=sys.platform != "win32")

    def cancel(self, run_id: str) -> dict:
        folder = self._folder(run_id)
        data = _read(folder / "run.json") or {}
        if data.get("status") in FINAL:
            return data
        (folder / "cancel").write_text(_now(), encoding="utf-8")
        if data.get("status") == "queued":
            data.update(status="cancelled", finished=_now())
            _write(folder / "run.json", data)
        return data

    def refresh_catalogue(self) -> dict:
        if self.s.test_runner == "off":
            raise TestingError(403, "TEST_RUNNER=off: refresh it with `python -m tests catalogue`")
        if self.s.test_runner == "local":
            env = os.environ | {"TESTRUNS_DIR": str(self.root)}
            subprocess.Popen([sys.executable, "-m", "tests", "catalogue"], cwd=self.tests_dir.parent, env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:  # the worker builds it when it sees a queued run of the pseudo-suite "catalogue"
            folder = self.root / f"{time.strftime('%Y%m%d-%H%M%S')}-catalogue"
            folder.mkdir(parents=True, exist_ok=True)
            _write(folder / "run.json", {"id": folder.name, "suite": "catalogue", "title": "Refresh the catalogue",
                                         "status": "queued", "params": {}, "trigger": "ui", "created": _now()})
        return {"refreshing": True}

    # ── drafts: conversation tests added on the page, run as the pack "drafts", reviewed into a real pack in git ──
    def _drafts_path(self) -> Path:
        return self.root / "_drafts" / "conversation.yaml"

    def drafts(self) -> list[dict]:
        try:
            return yaml.safe_load(self._drafts_path().read_text(encoding="utf-8")) or []
        except OSError:
            return []

    def save_draft(self, item: dict) -> dict:
        item = self._check_draft(item)
        items = [d for d in self.drafts() if d["id"] != item["id"]] + [item]
        path = self._drafts_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(items, allow_unicode=True, sort_keys=False, width=140), encoding="utf-8")
        return item

    def delete_draft(self, item_id: str) -> None:
        items = self.drafts()
        left = [d for d in items if d["id"] != item_id]
        if len(left) == len(items):
            raise TestingError(404, "draft not found")
        self._drafts_path().write_text(yaml.safe_dump(left, allow_unicode=True, sort_keys=False, width=140), encoding="utf-8")

    @staticmethod
    def _check_draft(item: dict) -> dict:
        if not isinstance(item, dict) or not ITEM_ID.match(str(item.get("id") or "")):
            raise TestingError(422, "id: letters, digits, - _ . (up to 60)")
        caller = item.get("caller")
        if caller not in (None, "") and not re.fullmatch(r"90000001\d\d", str(caller)):
            raise TestingError(422, "caller: empty (unknown caller) or a demo mobile 9000000101-9000000199")
        turns = item.get("turns") or []
        if not 1 <= len(turns) <= 8:
            raise TestingError(422, "1 to 8 turns")
        clean_turns = []
        for t in turns:
            if set(t) - PACK_TURN_KEYS:
                raise TestingError(422, f"turn keys: {sorted(PACK_TURN_KEYS)}")
            say = str(t.get("say") or "").strip()
            if not say or len(say) > 400:
                raise TestingError(422, "every turn needs what the caller says (up to 400 characters)")
            if re.search(r"\b\d{6}\b", say):
                raise TestingError(422, "no 6-digit codes in a test: verification is automatic")
            outcome = t.get("outcome") or []
            if not outcome or set(outcome) - OUTCOMES:
                raise TestingError(422, f"outcome: one or more of {sorted(OUTCOMES)}")
            row = {"say": say, "outcome": list(outcome)}
            for k in ("has", "has_any", "lacks", "kinds"):
                if t.get(k):
                    row[k] = [str(x)[:120] for x in t[k]][:10]
            if t.get("first_kind"):
                row["first_kind"] = str(t["first_kind"])[:30]
            if t.get("max_words") not in (None, ""):
                row["max_words"] = int(t["max_words"])
            clean_turns.append(row)
        tags = [str(x)[:30] for x in (item.get("tags") or [])][:8]
        return {"id": item["id"], "cls": str(item.get("cls") or "draft")[:40], "caller": str(caller) if caller else None,
                "tags": tags, "turns": clean_turns, "note": str(item.get("note") or "")[:300], "added": _now()}
