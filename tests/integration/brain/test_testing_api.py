"""The Testing page's API (/api/v1/testing, ADR 0039) and the engine test's results API (/api/v1/voicetest): lists runs,
serves results, logs and recordings, and nothing outside them; starts runs only when allowed."""

import json

import pytest


@pytest.fixture
def run_dir(container):
    root = container.settings.data_dir / "voicetest" / "t-run"
    (root / "wav").mkdir(parents=True, exist_ok=True)
    (root / "meta.json").write_text(json.dumps({"tag": "t-run", "started": "2026-12-05T10:00:00", "calls": ["C01"],
                                                "variants": {"builtin": {"label": "Built-in"}}}), encoding="utf-8")
    (root / "summary.json").write_text(json.dumps({"tag": "t-run", "variants": [], "verdict": {"winner": "builtin"}}),
                                       encoding="utf-8")
    (root / "wav" / "C01_builtin_r0.wav").write_bytes(b"RIFF0000WAVE")
    yield root
    import shutil

    shutil.rmtree(root, ignore_errors=True)


def test_lists_and_reads_a_run(client, run_dir):
    runs = client.get("/api/v1/voicetest/runs").json()
    row = next(r for r in runs if r["tag"] == "t-run")
    assert row["winner"] == "builtin" and row["calls"] == 1 and row["variants"][0]["label"] == "Built-in"
    assert client.get("/api/v1/voicetest/runs/t-run").json()["verdict"]["winner"] == "builtin"
    r = client.get("/api/v1/voicetest/runs/t-run/audio/C01_builtin_r0.wav")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"


@pytest.mark.parametrize("path", ["/api/v1/voicetest/runs/nope", "/api/v1/voicetest/runs/..",
                                  "/api/v1/voicetest/runs/t-run/audio/..%2Fmeta.json",
                                  "/api/v1/voicetest/runs/t-run/audio/meta.json",
                                  "/api/v1/voicetest/runs/t-run/audio/missing.wav"])
def test_nothing_outside_the_runs(client, run_dir, path):
    assert client.get(path).status_code == 404


# ───────── the Testing page's API (ADR 0039) ─────────
import shutil  # noqa: E402


def _record(root, run_id, suite, status, items, created):
    folder = root / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "run.json").write_text(json.dumps({"id": run_id, "suite": suite, "title": suite, "status": status,
                                                 "created": created, "params": {}, "git": {"commit": "abc1234"},
                                                 "metrics": {"pass_rate": 90.0, "by_class": {"x": 1}}}), encoding="utf-8")
    (folder / "items.jsonl").write_text("".join(json.dumps(i) + "\n" for i in items), encoding="utf-8")
    (folder / "log.txt").write_text("line 1\nline 2\n", encoding="utf-8")
    return folder


@pytest.fixture
def testruns(container):
    root = container.settings.data_dir / "testruns"
    _record(root, "20261201-100000-unit", "unit", "passed",
            [{"id": "unit/a.py::t1", "status": "passed"}, {"id": "unit/a.py::t2", "status": "passed"}], "2026-12-01T10:00:00+00:00")
    _record(root, "20261202-100000-unit", "unit", "failed",
            [{"id": "unit/a.py::t1", "status": "failed", "message": "boom"}], "2026-12-02T10:00:00+00:00")
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def runner(container):
    """Lets the page ask for runs (queue mode: written to disk, a worker would pick them up; nothing is started)."""
    before = container.settings.test_runner
    container.settings.test_runner = "queue"
    yield container.settings
    container.settings.test_runner = before


def test_runs_list_old_engine_runs_and_details(client, testruns, run_dir):
    rows = client.get("/api/v1/testing/runs").json()
    ids = [r["id"] for r in rows]
    assert ids[:3] == ["vt-t-run", "20261202-100000-unit", "20261201-100000-unit"]  # newest first (the engine run is 5 Dec)
    legacy = next(r for r in rows if r["id"] == "vt-t-run")  # an engine-test run from before the Testing page
    assert legacy["suite"] == "voice-engine" and legacy["links"]["voicetest_tag"] == "t-run" and legacy["legacy"]
    assert rows[1]["metrics"] == {"pass_rate": 90.0}  # the list keeps headline numbers, not the nested ones
    one = client.get("/api/v1/testing/runs/20261202-100000-unit").json()
    assert one["items"][0]["message"] == "boom" and one["metrics"]["by_class"] == {"x": 1}
    assert client.get("/api/v1/testing/runs/20261202-100000-unit/log").text.startswith("line 1")
    assert [r["id"] for r in client.get("/api/v1/testing/runs?suite=voice-engine").json()] == ["vt-t-run"]


def test_history_of_one_test(client, testruns):
    h = client.get("/api/v1/testing/history", params={"suite": "unit", "item": "unit/a.py::t1"}).json()
    assert [x["status"] for x in h] == ["failed", "passed"] and h[0]["commit"] == "abc1234"


@pytest.mark.parametrize("path", ["/api/v1/testing/runs/nope", "/api/v1/testing/runs/.hidden", "/api/v1/testing/runs/_drafts",
                                  "/api/v1/testing/runs/..%2F..%2Fpg/log", "/api/v1/testing/runs/vt-nope"])
def test_nothing_outside_the_runs_folder(client, testruns, path):
    assert client.get(path).status_code == 404


def test_starting_is_off_by_default(client, container):
    from app.config import Settings

    assert Settings.model_fields["test_runner"].default == "off"  # the code's default, whatever brain/.env says
    before = container.settings.test_runner
    container.settings.test_runner = "off"  # the shared test container reads brain/.env, which may say queue
    try:
        r = client.post("/api/v1/testing/runs", json={"suite": "unit"})
        assert r.status_code == 403 and "TEST_RUNNER" in r.json()["detail"]
        assert client.get("/api/v1/testing").json()["runner"] == "off"
    finally:
        container.settings.test_runner = before


def test_start_checks_options_and_cost_then_queues(client, container, runner):
    root = container.settings.data_dir / "testruns"
    try:
        assert client.post("/api/v1/testing/runs", json={"suite": "nope"}).status_code == 404
        assert client.post("/api/v1/testing/runs", json={"suite": "unit", "params": {"rm": "-rf"}}).status_code == 422
        assert client.post("/api/v1/testing/runs", json={"suite": "load", "params": {"seconds": 99999}}).status_code == 422
        assert client.post("/api/v1/testing/runs", json={"suite": "unit", "params": {"match": "a\nb"}}).status_code == 422
        # a paid run needs an explicit cost confirmation
        r = client.post("/api/v1/testing/runs", json={"suite": "conversation", "params": {"mode": "live"}})
        assert r.status_code == 409 and "paid" in r.json()["detail"]
        r = client.post("/api/v1/testing/runs", json={"suite": "conversation", "params": {"mode": "live"}, "confirm_cost": True})
        assert r.status_code == 201
        run = r.json()
        assert run["status"] == "queued" and run["paid"] and run["params"]["max_live_calls"] == 60  # defaults filled
        assert (root / run["id"] / "run.json").exists()
        cancelled = client.post(f"/api/v1/testing/runs/{run['id']}/cancel").json()
        assert cancelled["status"] == "cancelled"  # never started: cancelled at once
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_drafts_are_checked_saved_and_removed(client, container):
    item = {"id": "Q1-fd-rate", "caller": None, "turns": [{"say": "What is the FD rate for 1 year?", "outcome": ["answered", "clarify"],
                                                          "has_any": ["%"]}]}
    try:
        saved = client.post("/api/v1/testing/drafts", json=item).json()
        assert saved["id"] == "Q1-fd-rate" and saved["cls"] == "draft"
        assert [d["id"] for d in client.get("/api/v1/testing/drafts").json()] == ["Q1-fd-rate"]
        bad = [{**item, "id": "../x"}, {**item, "caller": "9876543210"},
               {**item, "turns": [{"say": "my code is 123456", "outcome": ["answered"]}]},
               {**item, "turns": [{"say": "hi", "outcome": ["maybe"]}]},
               {**item, "turns": [{"say": "hi", "outcome": ["answered"], "exec": "x"}]}]
        for b in bad:
            assert client.post("/api/v1/testing/drafts", json=b).status_code == 422
        assert client.delete("/api/v1/testing/drafts/Q1-fd-rate").status_code == 200
        assert client.get("/api/v1/testing/drafts").json() == []
    finally:
        shutil.rmtree(container.settings.data_dir / "testruns", ignore_errors=True)
