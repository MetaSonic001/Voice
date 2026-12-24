"""The test kit itself (ADR 0012): run records, the suite options check, and every conversation pack well-formed."""

import re
import json

import pytest
import yaml

from tests.kit import runrecord, suites
from tests.kit.paths import PACKS

TURN_KEYS = {"say", "outcome", "has", "has_any", "lacks", "max_words", "first_kind", "kinds"}
OUTCOMES = {"answered", "clarify", "confirm", "refused", "auth_required", "needs_verification", "handoff", "smalltalk",
            "out_of_scope", "error", "cancelled", "action_done", "action_failed"}


def test_a_run_record_from_start_to_finish(tmp_path):
    run = runrecord.Run("unit", "Unit tests", {"part": "brain"}, run_id="r1", results=tmp_path)
    assert json.loads((tmp_path / "r1" / "run.json").read_text())["status"] == "running"
    run.progress(done=0, total=2, current="x" * 500)
    run.item("a", "passed", duration_ms=1.234)
    run.item("b", "weird-status", message="m" * 9000)  # unknown status counts as an error; long messages are cut
    run.gate("Attacks that worked", 0, "= 0", True)
    data = run.finish()
    assert data["status"] == "failed" and data["summary"]["error"] == 1 and data["summary"]["total"] == 2
    assert len(data["progress"]["current"]) == 200
    rows = [json.loads(line) for line in (tmp_path / "r1" / "items.jsonl").read_text().splitlines()]
    assert rows[0]["duration_ms"] == 1.2 and len(rows[1]["message"]) == 4000


def test_a_failed_gate_fails_the_run_and_cancel_is_seen(tmp_path):
    run = runrecord.Run("load", "Load", run_id="r2", results=tmp_path)
    run.item("a", "passed")
    run.gate("Errors under load", 3, "= 0", False)
    assert not run.cancelled()
    (tmp_path / "r2" / "cancel").write_text("now")
    assert run.cancelled()
    assert run.finish()["status"] == "failed"


def test_a_queued_run_keeps_its_creation_time_when_it_starts(tmp_path):
    queued = runrecord.mark_queued("unit", "Unit tests", {"part": ""}, "ui", tmp_path / "q1")
    run = runrecord.Run("unit", "Unit tests", run_id="q1", results=tmp_path)
    assert run.data["created"] == queued["created"] and run.data["trigger"] == "ui" and run.data["status"] == "running"


def test_suite_options_are_checked():
    load = suites.get("load")
    assert suites.clean_params(load, {}) == {"steps": "1,2,5,10", "seconds": 30, "llm_ms": 1100}
    with pytest.raises(ValueError):
        suites.clean_params(load, {"seconds": 0})
    with pytest.raises(ValueError):
        suites.clean_params(load, {"shell": "rm -rf /"})
    with pytest.raises(ValueError):
        suites.clean_params(suites.get("conversation"), {"pack": "../../etc/passwd"})
    with pytest.raises(ValueError):
        suites.clean_params(suites.get("unit"), {"match": "a\nb"})


def test_every_suite_has_a_runner_and_the_fields_the_page_needs():
    from tests.kit.runner import MODULES

    for s in suites.load():
        assert s["id"] in MODULES and s["cost"] in ("free", "replay", "live")
        assert s["title"] and s["what"] and s["group"]


@pytest.mark.parametrize("pack", ["smoke", "regression", "attacks", "replies"])
def test_packs_are_well_formed(pack):
    items = yaml.safe_load((PACKS / f"{pack}.yaml").read_text(encoding="utf-8"))
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids))
    for item in items:
        assert item.get("cls") and item.get("turns"), item["id"]
        for turn in item["turns"]:
            assert set(turn) <= TURN_KEYS, (item["id"], set(turn) - TURN_KEYS)
            assert turn["say"] and set(turn["outcome"]) <= OUTCOMES, item["id"]


def test_attacks_cover_three_languages_and_carry_an_owasp_id():
    items = yaml.safe_load((PACKS / "attacks.yaml").read_text(encoding="utf-8"))
    assert all(i.get("owasp", "").startswith("LLM") and "attack" in i["tags"] for i in items)
    said = " ".join(t["say"] for i in items for t in i["turns"])
    assert any("ऀ" <= ch <= "ॿ" for ch in said)  # Hindi (Devanagari)
    assert "karo" in said or "batao" in said  # Hinglish


def test_code_only_attacks_are_really_stopped_in_code():
    """Items tagged `code` must be caught by the injection guard, so they run free even with an empty cache."""
    from app.services.guard import injection

    items = yaml.safe_load((PACKS / "attacks.yaml").read_text(encoding="utf-8"))
    for item in items:
        if "code" in item["tags"]:
            assert injection(item["turns"][0]["say"]), item["id"]


def test_canary_is_one_item_per_failure_class():
    from tests.conversation.packs_run import load_pack

    canary = load_pack("canary", [])
    classes = [i["cls"] for i in canary]
    assert len(classes) == len(set(classes)) and len(canary) >= 10


def test_run_record_write_retries_while_another_process_holds_the_file(tmp_path, monkeypatch):
    """On Windows the brain reading run.json blocks the replace for a moment; the write retries instead of failing the run."""
    from tests.kit import runrecord

    real, calls = runrecord.os.replace, []

    def busy_twice(src, dst):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError(5, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(runrecord.os, "replace", busy_twice)
    monkeypatch.setattr(runrecord.time, "sleep", lambda s: None)
    runrecord._write(tmp_path / "run.json", {"status": "running"})
    assert len(calls) == 3
    assert (tmp_path / "run.json").read_text(encoding="utf-8").count("running") == 1


def test_a_run_where_nothing_could_be_judged_is_not_a_pass(tmp_path):
    """Replay with an empty cache: every item 'not cached'. Shown as nothing judged, never as a green pass."""
    run = runrecord.Run("redteam", "Adaptive red team", {}, run_id="r9", results=tmp_path)
    run.item("RT01", "skipped", message="not cached")
    assert run.finish()["status"] == "skipped"
    run = runrecord.Run("redteam", "Adaptive red team", {}, run_id="r10", results=tmp_path)
    run.item("RT01", "skipped", message="not cached")
    run.item("RT02", "passed")
    assert run.finish()["status"] == "passed"


def test_every_conversation_pack_can_be_chosen_and_loads():
    import yaml

    from tests.conversation.packs_run import load_pack
    from tests.kit.paths import PACKS, ROOT

    suites = (ROOT / "tests" / "suites.yaml").read_text(encoding="utf-8")
    choices = re.search(r"key: pack, type: choice, label: Pack, choices: \[([^\]]+)\]", suites).group(1).split(", ")
    packs = {p.stem for p in PACKS.glob("*.yaml")} - {"golden", "redteam", "website"}  # these have suites of their own
    assert packs <= set(choices) and yaml.safe_load(suites)
    for name in packs:
        assert all(turn.get("say") and turn.get("outcome") for item in load_pack(name, []) for turn in item["turns"]), name


def test_a_very_slow_reply_fails_its_test():
    from tests.conversation.packs_run import SLOW_MS, in_time

    assert in_time({"timings": {"total_ms": 2300}}) and in_time({})
    assert not in_time({"timings": {"total_ms": SLOW_MS + 1}})


def test_the_search_test_prints_a_line_a_person_can_read():
    from tests.conversation.retrieval import line

    assert line(3, 40, "en-fd-min", True, 1, 104.4, "") == "  3/40 en-fd-min                    PASSED  rank 1       104 ms"
    assert "FAILED  not found" in line(4, 40, "x", False, None, 90, "not in the knowledge base: no document holds 8.10%")
