"""The journey platform (ADR 0011): capabilities, the flow engine and its checks, the bank's own journeys in a live call,
saved tests and the editor's endpoints."""

import copy
from dataclasses import replace

import pytest

from app.services import content, flowtests, runtime
from app.services.capabilities import RunContext
from app.services.content import SEED, build, read_seed
from app.services.flows import Engine, FlowError, validate
from app.services.personal import PersonalQuery
from app.services.releases import ReleaseError, apply_changes, platform_problems


@pytest.fixture
def ravi(container):
    return container.bank.customer(container.bank.find_by_mobile("9000000101").cif)


@pytest.fixture(autouse=True)
def clean_catalogue():
    yield
    content.use(None)
    content.set_live(SEED)
    content._pins.clear()
    content._previews.clear()


def test_seed_journeys_are_valid():
    for jid, flow in SEED.flows.items():
        assert not [p for p in validate(flow, SEED) if p["level"] == "error"], jid
    assert platform_problems(SEED) == []


def test_saved_tests_pass_with_coverage(container):
    result = flowtests.run_all(SEED, container.bank, container.settings.demo_today)
    assert result["failed"] == 0, [r for r in result["results"] if not r["passed"]]
    assert result["coverage"]["balance"]["tests"] >= 5 and result["coverage"]["block"]["responses"][0] >= 3


def test_engine_enforces_verification_and_consent(container, ravi):
    today = container.settings.demo_today
    no_caller = RunContext("en", None, {"topic": "balance"}, today, simulate=True, caller={"verified": False})
    with pytest.raises(FlowError, match="verified"):
        Engine(SEED).start("balance", no_caller)
    # an action straight after planning, without the confirming question: refused by the checker and by the engine
    flow = copy.deepcopy(SEED.flows["block"])
    flow["steps"]["ready"]["rules"][0]["next"] = "change"
    cat = build(read_seed(), {"flows": {"block": flow}})
    assert any("must come right after the 'yes'" in p["text"] for p in validate(cat.flows["block"], cat))
    ctx = RunContext("en", ravi, {"card": "credit", "card_last4": "6712", "block": "temporary"}, today, simulate=True,
                     caller={"verified": True})
    with pytest.raises(FlowError, match="yes first"):
        Engine(cat).start("block", ctx)


def test_checker_finds_broken_flows():
    flow = copy.deepcopy(SEED.flows["balance"])
    flow["steps"]["route"].pop("else")
    flow["steps"]["hold_line"]["next"] = "nowhere"
    flow["steps"]["no_hold"]["next"] = "hold_why"  # hold_why -> no_hold -> hold_why: a silent loop
    flow["steps"]["no_hold"]["values"] = {}
    flow["steps"]["balance_line"]["values"] = {"acct": "account.nope"}
    texts = " | ".join(p["text"] for p in validate(flow, SEED))
    for wanted in ("otherwise", "doesn't exist", "loop", "Unknown field", "Fill the blank {amt}"):
        assert wanted in texts, wanted


def _custom(mode: str):
    flow = {"id": "branch_hours", "name": "Branch hours", "status": "enabled", "mode": mode, "hook": "custom", "entry": [],
            "start": "say", "steps": {"say": {"id": "say", "type": "say", "label": "Hours", "response": "pm.hours",
                                              "values": {}, "next": "end"},
                                      "end": {"id": "end", "type": "end", "label": "Done", "outcome": "answered"}}}
    intent = {"name": "Branch hours", "journey": "branch_hours", "description": "When branches open.",
              "examples": {"en": ["When does my branch open?", "Branch timings", "Is the branch open on Saturday?"]}}
    return build(read_seed(), {"responses": {"pm.hours": {"name": "Branch hours"}},
                               "messages": {"pm.hours": {"en": "Most branches open on weekdays and alternate Saturdays."}},
                               "flows": {"branch_hours": flow}, "intents": {"branch_hours": intent | {"recognition": "custom"}}})


def test_created_responses_need_translations_and_cant_be_removed_while_used():
    cat = _custom("legacy")
    assert cat.text("pm.hours")["en"].startswith("Most branches")
    body = apply_changes({}, {"responses": {"pm.hours": {"name": "Branch hours"}},
                              "messages": {"pm.hours": {"en": "Most branches open on weekdays."}},
                              "flows": {"branch_hours": cat.flows["branch_hours"]}}, {})
    from app.services.releases import needs_translation, problems

    assert ("pm.hours", ["hi", "hinglish"]) in needs_translation(body)
    assert any("adds a figure" in p["text"] for p in problems(apply_changes(body, {"messages": {"pm.hours": {"en": "Open 10 to 4."}}}, {})))
    with pytest.raises(ReleaseError, match="still used"):
        apply_changes(body, {"responses": {"pm.hours": None}}, {})


def test_phrase_rule_picks_the_salary_label(ravi, container):
    ctx = RunContext("en", ravi, PersonalQuery(topic="balance", account="salary").__dict__, container.settings.demo_today,
                     simulate=True, caller={"verified": True})
    result = Engine(SEED).start("balance", ctx)
    assert "your salary account, the Value account ending 4521" in result.sentences[0]


def test_editor_endpoints(client, container):
    view = client.get("/api/v1/content").json()
    assert view["flows"]["balance"]["problems"] == [] and view["capabilities"]["capabilities"]
    assert any(u["kind"] == "flow" for u in view["usage"]["bank.balance"])
    sim = client.post("/api/v1/content/simulate", json={"journey": "block", "caller": "9000000101",
                                                         "request": {"card": "credit", "card_last4": "6712"}}).json()
    assert sim["outcome"] == "clarify" and sim["run"]
    sim = client.post("/api/v1/content/simulate", json={"journey": "block", "caller": "9000000101", "reply": "permanently",
                                                         "run": sim["run"]}).json()
    assert sim["outcome"] == "confirm" and "can't be undone" in " ".join(sim["said"])
    ran = client.post("/api/v1/content/tests/run", json={}).json()
    assert ran["failed"] == 0 and client.get("/api/v1/content").json()["draft"]["evidence"]["passed"] == ran["passed"]
    req = client.post("/api/v1/content/requests", json={"journey": "balance", "need": "Callers ask when a hold will clear.",
                                                        "missing": "Expected clearing date of a hold"}).json()
    assert client.patch(f"/api/v1/content/requests/{req['id']}", json={"status": "reviewing"}).json()["status"] == "reviewing"
    assert client.get("/api/v1/content/requests?journey=balance").json()[0]["need"].startswith("Callers ask")


def test_a_draft_test_call_runs_the_draft_and_records_why(client, container):
    session = client.post("/api/v1/sessions", json={"draft": True}).json()
    assert session["draft"] and content.is_preview(session["id"])
    reply = client.post("/api/v1/ask", json={"question": "thanks", "session_id": session["id"]}).json()
    trace = container.traces.get(reply["trace_id"])
    assert "smalltalk.thanks" in trace["data"]["phrases"]  # "why did Vaani say this?"


def test_the_banks_own_journeys_reach_the_model_only_when_live():
    assert runtime.for_prompt(SEED) == ""  # none published: the agent's instructions are unchanged
    live = _custom("live")
    assert "- branch_hours: Branch hours" in runtime.for_prompt(live) and "Branch timings" in runtime.for_prompt(live)
    assert runtime.journey_of(live, "branch_hours") == ("branch_hours", False)  # no bank data: no verification needed
    assert runtime.for_prompt(_custom("legacy")) == "" and runtime.journey_of(_custom("legacy"), "branch_hours") is None
    assert runtime.journey_of(replace(_custom("legacy"), preview=True), "branch_hours")  # a test call on the draft


def test_a_live_journey_answers_in_a_call(client, container, monkeypatch):
    llm = container.conversation.agent.llm
    monkeypatch.setattr(llm, "reply", lambda messages: '@dept general\n@lang en\n@do journey {"intent": "branch_hours"}\nSure.')
    live = _custom("live")
    content.set_live(live)
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    reply = client.post("/api/v1/ask", json={"question": "When does my branch open?", "session_id": sid}).json()
    assert reply["outcome"] == "answered" and "alternate Saturdays" in reply["answer"], reply
