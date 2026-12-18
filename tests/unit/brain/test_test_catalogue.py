"""The Testing page's list of tests is read from the test files without running them, and follows every change."""

import os
import time
from pathlib import Path

import pytest

from app.services import test_catalogue

SUITES = [{"id": "unit", "path": "tests/unit"}, {"id": "voice-engine"}, {"id": "turntaking"}]


def _repo(tmp_path):
    tests = tmp_path / "tests"
    (tests / "unit" / "brain").mkdir(parents=True)
    (tests / "suites.yaml").write_text("[]", encoding="utf-8")
    (tests / "unit" / "brain" / "test_a.py").write_text('''"""Money rules.

More detail that the page does not show."""
import pytest

raise SystemExit("this file must never be run by the catalogue")

CASES = [1, 2, 3]


@pytest.fixture
def testruns():  # a fixture whose name starts with "test": pytest does not run it, so it is not counted
    return []


def test_round_rupees():
    """Amounts are spoken in whole rupees."""


@pytest.mark.parametrize("n", CASES)
def test_cases(n):
    pass


class TestOtp:
    @pytest.mark.slow
    def test_masked(self):
        pass
''', encoding="utf-8")
    return tests


def test_tests_files_and_descriptions_are_read_without_running_anything(tmp_path):
    tests = _repo(tmp_path)
    c = test_catalogue.build(tests, tmp_path / "runs", SUITES)
    unit = c["suites"]["unit"]
    assert unit["count"] == 5  # 1 + 3 parametrized cases + 1 in a class
    assert unit["files"] == [{"file": "tests/unit/brain/test_a.py", "doc": "Money rules.", "count": 5}]
    by = {t["name"]: t for t in unit["tests"]}
    assert by["test_round_rupees"]["doc"] == "Amounts are spoken in whole rupees."
    assert by["test_cases"]["cases"] == 3
    assert by["TestOtp::test_masked"]["tags"] == ["unit", "brain", "slow"]


def test_a_new_or_removed_test_file_shows_at_the_next_read(tmp_path):
    tests = _repo(tmp_path)
    first = test_catalogue.catalogue(tests, tmp_path / "runs", SUITES)
    assert test_catalogue.catalogue(tests, tmp_path / "runs", SUITES) is first  # nothing changed: kept in memory
    new = tests / "unit" / "brain" / "test_b.py"
    new.write_text("def test_new():\n    pass\n", encoding="utf-8")
    assert test_catalogue.catalogue(tests, tmp_path / "runs", SUITES)["suites"]["unit"]["count"] == 6
    new.unlink()
    assert test_catalogue.catalogue(tests, tmp_path / "runs", SUITES)["suites"]["unit"]["count"] == 5
    edited = tests / "unit" / "brain" / "test_a.py"
    edited.write_text(edited.read_text(encoding="utf-8") + "\n\ndef test_more():\n    pass\n", encoding="utf-8")
    later = time.time() + 5
    os.utime(edited, (later, later))
    assert test_catalogue.catalogue(tests, tmp_path / "runs", SUITES)["suites"]["unit"]["count"] == 6


def test_voice_calls_are_read_as_literals_and_code_built_suites_come_from_the_last_run(tmp_path):
    tests = _repo(tmp_path)
    (tests / "voice" / "engine").mkdir(parents=True)
    (tests / "voice" / "engine" / "calls.py").write_text('''RAVI = "9000000101"
CLIPS = {"hi": ("en", "Hello there", "")}
CALLS = [{"id": "C01", "lang": "en", "caller": RAVI, "what": "greeting", "steps": [{"say": "hi"}]}]
''', encoding="utf-8")
    run = tmp_path / "runs" / "20261216-120000-turntaking"
    run.mkdir(parents=True)
    (run / "items.jsonl").write_text('{"id": "S1", "name": "pause mid-question", "group": "A"}\n', encoding="utf-8")
    c = test_catalogue.build(tests, tmp_path / "runs", SUITES)
    assert c["suites"]["voice-engine"]["tests"][0]["doc"] == "Hello there"
    assert c["suites"]["turntaking"]["source"] == "last run 20261216-120000-turntaking"
    assert c["suites"]["turntaking"]["tests"][0]["name"] == "pause mid-question"


def test_turn_taking_scenarios_match_the_bench_and_load_is_one_test(tmp_path):
    from tests.voice.turntaking.scenarios import build

    real = Path(__file__).resolve().parents[2]  # the repo's tests/
    manifest = real / "voice" / "turntaking" / "audio" / "manifest.json"
    if not manifest.is_file():  # gitignored: only there after tests/voice/turntaking/make_audio.py
        pytest.skip("the bench audio is not made yet (make_audio.py)")
    rows = test_catalogue._turntaking(manifest)
    assert [r["id"] for r in rows] == [s.id for s in build()]  # same 70 scenarios, same order
    c = test_catalogue.build(_repo(tmp_path), tmp_path / "runs", [{"id": "load"}])
    assert c["suites"]["load"]["count"] == 1
