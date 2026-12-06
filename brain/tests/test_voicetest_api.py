"""The /voicetest results API: lists runs, serves a run's summary and its recordings, and nothing outside them."""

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
