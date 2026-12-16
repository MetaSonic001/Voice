"""The catalogue: every test the Testing page can show, without running anything (ADR 0039).

    python -m tests catalogue          writes <results>/catalogue.json (the runner's worker also does it on start)

Per suite, the tests or items in it, each with its id, name, group, a one-line description and tags:
- pytest suites: collected with `--collect-only` and a small plugin that keeps each test's docstring;
- conversation packs and the golden set: from their YAML;
- the turn-taking bench: its scenarios; the voice engine test: its calls.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from tests.kit import suites
from tests.kit.paths import PACKS, ROOT, VOICE_ENGINE
from tests.kit.runrecord import RESULTS, _write, now


def _pytest(path: str) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "collected.json"
        env = os.environ | {"CATALOGUE_OUT": str(out), "PYTHONIOENCODING": "utf-8"}
        subprocess.run([sys.executable, "-m", "pytest", path, "--collect-only", "-q", "-p", "tests.kit.pytest_collect",
                        "-p", "no:cacheprovider"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        return json.loads(out.read_text(encoding="utf-8")) if out.exists() else []


def _pack(name: str) -> list[dict]:
    rows = []
    for item in yaml.safe_load((PACKS / f"{name}.yaml").read_text(encoding="utf-8")) or []:
        turns = item.get("turns") or []
        rows.append({"id": item["id"], "name": turns[0]["say"] if turns else item["id"], "group": f"{name} · {item.get('cls', '')}",
                     "doc": " → ".join(t["say"] for t in turns), "tags": [name] + (item.get("tags") or []) +
                     ([item["owasp"]] if item.get("owasp") else []), "caller": item.get("caller"),
                     "turns": [{k: v for k, v in t.items()} for t in turns]})
    return rows


def _golden() -> list[dict]:
    rows = []
    for item in yaml.safe_load((PACKS / "golden.yaml").read_text(encoding="utf-8")) or []:
        expect = item["expect"] if isinstance(item["expect"], list) else [item["expect"]]
        rows.append({"id": item["id"], "name": item["q"], "group": item.get("lang", "en"),
                     "doc": f"expect {', '.join(expect)}" + (f"; figures {item['facts']}" if item.get("facts") else "")
                     + (f"; source {', '.join(item['sources'])}" if item.get("sources") else ""),
                     "tags": [item.get("lang", "en")] + expect})
    return rows


def _scenarios() -> list[dict]:
    here = ROOT / "tests" / "voice" / "turntaking"
    if not (here / "audio" / "manifest.json").exists():
        return []
    sys.path.insert(0, str(here))
    try:
        from scenarios import build
        from tests.voice.turntaking.suite import GROUPS

        return [{"id": s.id, "name": s.note or s.id, "group": f"{s.group}. {GROUPS.get(s.group, '')}", "doc": s.note or "",
                 "tags": [s.group]} for s in build()]
    except Exception:  # the bench needs its audio and numpy; the catalogue must not fail because of it
        return []


def _calls() -> list[dict]:
    sys.path.insert(0, str(VOICE_ENGINE))
    try:
        from calls import CALLS, CLIPS
    except Exception:
        return []
    rows = []
    for c in CALLS:
        said = [CLIPS[s["clip"]][1] for s in c.get("steps", []) if s.get("clip") in CLIPS]
        rows.append({"id": c["id"], "name": c.get("what") or c["id"], "group": c.get("lang", ""),
                     "doc": " → ".join(said)[:600], "tags": [c.get("lang", "")] + (["noise"] if c.get("noise") else [])})
    return rows


def build() -> Path:
    out = {"built": now(), "suites": {}}
    for s in suites.load():
        sid = s["id"]
        if s.get("path"):
            tests = _pytest(s["path"])
        elif sid == "conversation":
            tests = [r for p in ("smoke", "regression", "attacks") for r in _pack(p)]
        elif sid in ("golden", "retrieval"):
            tests = _golden() if sid == "golden" else [r for r in _golden() if "source" in r["doc"]]
        elif sid == "turntaking":
            tests = _scenarios()
        elif sid == "voice-engine":
            tests = _calls()
        else:
            tests = []
        out["suites"][sid] = {"count": len(tests), "tests": tests}
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / "catalogue.json"
    _write(path, out)
    return path
