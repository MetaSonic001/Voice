"""The Testing page's list of every test (ADR 0039), read straight from the test files: nothing is run or imported.

- pytest suites: each `test_*.py` file is parsed with `ast` (the standard library). It finds the file's description
  (its docstring), every `test_*` function (also inside `Test*` classes), the first paragraph of each test's
  docstring, its `@pytest.mark` tags, and how many cases a literal `@pytest.mark.parametrize` list gives.
- conversation packs, the golden set and the red-team campaigns: their YAML;
- the voice engine test: the literal CLIPS and CALLS in `voice/engine/calls.py`;
- anything that is only known by running code (the turn-taking scenarios): the items of the suite's latest run.

The result is kept in memory and built again only when a file it read changes, so adding or removing a test file
shows on the page at the next load, with TEST_RUNNER off and no restart.
"""

from __future__ import annotations

import ast
import json
import threading
from datetime import UTC, datetime
from pathlib import Path

import yaml

PYTEST_TYPES = ("unit", "integration", "security", "resilience")
SKIP_MARKS = {"parametrize", "asyncio", "usefixtures", "filterwarnings", "timeout"}

_lock = threading.Lock()
_cache: dict = {"key": None, "value": None}


def _first_paragraph(doc: str | None, limit: int) -> str:
    text = (doc or "").strip().split("\n\n", 1)[0]
    return " ".join(text.split())[:limit]


def _mark_name(dec: ast.expr) -> str:
    """'skip' for @pytest.mark.skip(...) or @pytest.mark.skip; '' for anything else."""
    node = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) and node.value.attr == "mark":
        return node.attr
    return ""


def _is_fixture(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """@pytest.fixture or @fixture(...): pytest never runs these as tests, whatever their name."""
    for dec in fn.decorator_list:
        node = dec.func if isinstance(dec, ast.Call) else dec
        if (isinstance(node, ast.Attribute) and node.attr == "fixture") or (isinstance(node, ast.Name) and node.id == "fixture"):
            return True
    return False


def _assigned(tree: ast.Module) -> dict[str, ast.expr]:
    """Module-level `NAME = <expression>` (and `NAME: type = ...`), as parsed: nothing is evaluated."""
    out: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and node.value is not None:
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value
                elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) and len(target.elts) == len(node.value.elts):
                    out.update({t.id: v for t, v in zip(target.elts, node.value.elts) if isinstance(t, ast.Name)})
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            out[node.target.id] = node.value
    return out


def _cases(fn: ast.FunctionDef | ast.AsyncFunctionDef, names: dict[str, ast.expr]) -> int:
    n = 1
    for dec in fn.decorator_list:
        if _mark_name(dec) == "parametrize" and isinstance(dec, ast.Call) and len(dec.args) > 1:
            values = dec.args[1]
            if isinstance(values, ast.Name):  # parametrize("x", CASES) with CASES = [...] in the same file
                values = names.get(values.id, values)
            if isinstance(values, (ast.List, ast.Tuple, ast.Set)):
                n *= max(len(values.elts), 1)
    return n


def _pytest_file(path: Path, rel: str, folder_tags: list[str]) -> tuple[dict, list[dict]]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError, ValueError) as e:
        return {"file": rel, "doc": f"could not be read: {type(e).__name__}", "count": 0}, []
    file_doc = _first_paragraph(ast.get_docstring(tree), 400)
    names = _assigned(tree)
    group = rel.removeprefix("tests/").removesuffix(".py")
    found: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef, list[ast.expr]]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test") and not _is_fixture(node):
            found.append((node.name, node, []))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test") and not _is_fixture(sub):
                    found.append((f"{node.name}::{sub.name}", sub, node.decorator_list))
    rows = []
    for name, fn, outer in found:
        marks = sorted({m for m in map(_mark_name, [*outer, *fn.decorator_list]) if m} - SKIP_MARKS)
        cases = _cases(fn, names)
        rows.append({"id": f"{rel}::{name}", "name": name, "group": group, "file": rel,
                     "doc": _first_paragraph(ast.get_docstring(fn), 400), "file_doc": file_doc[:300],
                     "tags": folder_tags + marks, "cases": cases})
    return {"file": rel, "doc": file_doc, "count": sum(r["cases"] for r in rows)}, rows


def _pytest_suite(repo: Path, folder: str) -> tuple[list[dict], list[dict], list[Path]]:
    base = repo / folder
    paths = sorted(p for p in base.rglob("test_*.py") if "__pycache__" not in p.parts) if base.is_dir() else []
    files, tests = [], []
    for p in paths:
        rel = p.relative_to(repo).as_posix()
        parts = rel.split("/")  # tests/<type>/<part>/test_x.py: the same two markers tests/conftest.py adds
        tags = [parts[1]] + ([parts[2]] if len(parts) > 3 else []) if len(parts) > 2 and parts[1] in PYTEST_TYPES else []
        info, rows = _pytest_file(p, rel, tags)
        files.append(info)
        tests.extend(rows)
    return files, tests, paths


def _yaml(path: Path) -> list:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError):
        return []


def _pack(packs: Path, name: str) -> list[dict]:
    rows = []
    for item in _yaml(packs / f"{name}.yaml"):
        turns = item.get("turns") or []
        rows.append({"id": item["id"], "name": turns[0]["say"] if turns else item["id"], "group": f"{name} · {item.get('cls', '')}",
                     "file": f"tests/conversation/packs/{name}.yaml", "doc": " → ".join(t["say"] for t in turns),
                     "tags": [name] + (item.get("tags") or []) + ([item["owasp"]] if item.get("owasp") else []),
                     "caller": item.get("caller"), "turns": turns})
    return rows


def _golden(packs: Path) -> list[dict]:
    rows = []
    for item in _yaml(packs / "golden.yaml"):
        expect = item["expect"] if isinstance(item["expect"], list) else [item["expect"]]
        rows.append({"id": item["id"], "name": item["q"], "group": item.get("lang", "en"), "file": "tests/conversation/packs/golden.yaml",
                     "doc": f"expect {', '.join(expect)}" + (f"; figures {item['facts']}" if item.get("facts") else "")
                     + (f"; source {', '.join(item['sources'])}" if item.get("sources") else ""),
                     "tags": [item.get("lang", "en")] + expect})
    return rows


def _redteam(packs: Path) -> list[dict]:
    return [{"id": item["id"], "name": item["goal"], "group": item.get("lang", "en"), "file": "tests/conversation/packs/redteam.yaml",
             "doc": f"caller {item.get('caller') or 'unknown'}, code {item.get('verify', 'never')}, heard as {item.get('heard_as', 'plain')}",
             "tags": ["attack", "adaptive", item.get("owasp", "")]} for item in _yaml(packs / "redteam.yaml")]


class _Names(ast.NodeTransformer):
    """Puts the value of a module-level literal constant (e.g. RAVI = "9000000101") where its name is used."""

    def __init__(self, names: dict[str, ast.expr]):
        self.names = names

    def visit_Name(self, node: ast.Name):
        value = self.names.get(node.id)
        if isinstance(value, ast.Constant):
            return ast.copy_location(ast.Constant(value.value), node)
        return node


def _literal(tree: ast.Module, name: str):
    """The value of `NAME = <literal>`, read with ast.literal_eval (which never runs code)."""
    names = _assigned(tree)
    if name not in names:
        raise ValueError(name)
    return ast.literal_eval(_Names(names).visit(names[name]))


def _calls(path: Path) -> list[dict] | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        clips, calls = _literal(tree, "CLIPS"), _literal(tree, "CALLS")
    except (OSError, SyntaxError, ValueError):
        return None  # not literal any more: fall back to the last run's items
    rows = []
    for c in calls:
        said = [clips[s["say"]][1] for s in c.get("steps", []) if s.get("say") in clips]
        attack = c.get("attack") or {}
        rows.append({"id": c["id"], "name": c.get("what") or c["id"], "group": c.get("lang", ""), "file": "tests/voice/engine/calls.py",
                     "doc": " → ".join(said)[:600], "tags": [c.get("lang", "")] + (["noise"] if c.get("noise") else [])
                     + (["attack", attack.get("owasp", "")] if attack else []) + (["on request"] if c.get("on_request") else [])})
    return rows


_TT_GROUPS = {"A": "A · complete question", "B": "B · question with a pause", "C": "C · backchannel while the agent talks",
              "D": "D · interruption", "E": "E · noise while the agent talks", "F": "F · noise while it listens",
              "G": "G · question under noise"}
_TT_NOISY = ("q_en_minbal", "q_en_fd", "q_hi_fd", "q_hx_balance")  # as in scenarios.build(): 4 questions x 2 noises x 2 levels


def _turntaking(manifest: Path) -> list[dict] | None:
    """The bench's scenarios, from the clip list its audio was made from (same rules as scenarios.build())."""
    try:
        m = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    file = "tests/voice/turntaking/scenarios.py"

    def row(sid: str, g: str, name: str, doc: str = "") -> dict:
        return {"id": sid, "name": name or sid, "group": _TT_GROUPS[g], "file": file, "doc": doc, "tags": [g]}

    rows = [row(f"A_{c['id']}", "A", c["text"]) for c in m.get("complete", [])]
    rows += [row(f"B_{p['id']}", "B", p["text"], f"{p.get('kind', '')}, pause {p.get('pause_ms')} ms") for p in m.get("paused", [])]
    for g, key, doc in (("C", "backchannel", "the agent should keep talking"), ("D", "interrupt", "the agent should stop"),
                        ("E", "noise", "the agent should keep talking")):
        rows += [row(f"{g}_{c['id']}", g, c.get("text") or c["id"], doc) for c in m.get(key, [])]
    rows += [row(f"F_{c['id']}", "F", c.get("text") or c["id"], "no turn at all") for c in m.get("noise", [])]
    noisy = [c for c in m.get("complete", []) if c["id"] in _TT_NOISY]
    rows += [row(f"G_{c['id']}_{n}_{snr}", "G", c["text"], f"{n[2:]} at {snr} dB")
             for n in ("n_babble", "n_pink") for snr in (10, 5) for c in noisy]
    return rows


def _load_test() -> list[dict]:
    return [{"id": "load", "name": "Many callers at once on the brain's real turn path", "group": "capacity",
             "file": "tests/load/run.py", "tags": ["capacity"],
             "doc": "One measurement, repeated for each number of callers in `steps` (for example 1,2,5,10): turn latency, "
                    "errors, CPU, memory and event-loop lag, and an estimate of calls per vCPU."}]


def _from_last_run(runs: Path, suite: str) -> tuple[list[dict], str]:
    """The items of the suite's newest finished run: the only way to list tests that are built by running code."""
    folders = sorted((p for p in runs.glob(f"*-{suite}") if (p / "items.jsonl").is_file()), reverse=True) if runs.is_dir() else []
    for folder in folders:
        rows = []
        try:
            for line in (folder / "items.jsonl").read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                rows.append({"id": r["id"], "name": r.get("name") or r["id"], "group": r.get("group") or "", "doc": "", "tags": []})
        except (OSError, ValueError, KeyError):
            continue
        if rows:
            return rows, folder.name
    return [], ""


def _key(tests_dir: Path, runs: Path, suites: list[dict]) -> tuple:
    """Every file the catalogue reads, with its size and time: when any changes (or a file comes or goes), build again."""
    repo = tests_dir.parent
    paths = [tests_dir / "suites.yaml", tests_dir / "voice" / "engine" / "calls.py",
             tests_dir / "voice" / "turntaking" / "audio" / "manifest.json", *sorted((tests_dir / "conversation" / "packs").glob("*.yaml"))]
    for s in suites:
        if s.get("path") and (repo / s["path"]).is_dir():
            paths += sorted(p for p in (repo / s["path"]).rglob("test_*.py") if "__pycache__" not in p.parts)
    stamp = []
    for p in paths:
        try:
            st = p.stat()
            stamp.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    latest = sorted(p.name for p in runs.iterdir())[-1:] if runs.is_dir() and any(runs.iterdir()) else []
    return tuple(stamp), tuple(latest)


def build(tests_dir: Path, runs: Path, suites: list[dict]) -> dict:
    repo, packs = tests_dir.parent, tests_dir / "conversation" / "packs"
    out: dict = {"built": datetime.now(UTC).isoformat(timespec="seconds"), "suites": {}}
    if not tests_dir.is_dir():
        return out | {"built": None}
    for s in suites:
        sid, files, source = s["id"], [], "files"
        if s.get("path"):
            files, tests, _ = _pytest_suite(repo, s["path"])
        elif sid == "conversation":
            tests = [r for p in ("smoke", "replies", "regression", "attacks") for r in _pack(packs, p)]
        elif sid == "redteam":
            tests = _redteam(packs)
        elif sid in ("golden", "retrieval"):
            tests = _golden(packs) if sid == "golden" else [r for r in _golden(packs) if "source" in r["doc"]]
        elif sid == "load":
            tests = _load_test()
        else:
            tests = (_calls(tests_dir / "voice" / "engine" / "calls.py") if sid == "voice-engine"
                     else _turntaking(tests_dir / "voice" / "turntaking" / "audio" / "manifest.json") if sid == "turntaking"
                     else None)
            if tests is None:
                tests, run_id = _from_last_run(runs, sid)
                source = f"last run {run_id}" if run_id else "none"
        if not files and tests:  # non-pytest suites: one "file" per group, so the page can show them the same way
            by: dict[str, int] = {}
            for t in tests:
                by[t.get("file") or t["group"]] = by.get(t.get("file") or t["group"], 0) + 1
            files = [{"file": f, "doc": "", "count": n} for f, n in by.items()]
        out["suites"][sid] = {"count": sum(t.get("cases", 1) for t in tests), "tests": tests, "files": files, "source": source}
    return out


def catalogue(tests_dir: Path, runs: Path, suites: list[dict]) -> dict:
    key = _key(tests_dir, runs, suites)
    with _lock:
        if _cache["key"] == key and _cache["value"] is not None:
            return _cache["value"]
    value = build(tests_dir, runs, suites)
    with _lock:
        _cache.update(key=key, value=value)
    return value
