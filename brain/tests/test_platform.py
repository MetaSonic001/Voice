"""The journey platform (ADR 0035): capabilities, the flow engine and its checks, the code-vs-flow comparison, shadow and
live modes, custom intents, saved tests and the editor's endpoints.

The comparison test is the migration proof for "Balance and money on hold": on every demo caller, request variant and
language, the authored flow says exactly what the code says, with the same outcome and the same disclosures.
"""

import copy
from dataclasses import replace

import pytest

from app.domain import Request, Understanding
from app.services import content, flowtests, runtime
from app.services.capabilities import RunContext
from app.services.content import SEED, build, read_seed
from app.services.flows import Engine, FlowError, validate
from app.services.personal import PersonalQuery
from app.services.registry import task_for
from app.services.releases import ReleaseError, apply_changes, platform_problems
from app.services.understanding import UNDERSTAND_SCHEMA, UNDERSTAND_SCHEMA_LENIENT, UNDERSTAND_SYSTEM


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


def _with_flow(**changes):
    """The seed with the balance flow changed (mode, etc.)."""
    flow = copy.deepcopy(SEED.flows["balance"]) | changes
    return build(read_seed(), {"flows": {"balance": flow}})


def test_seed_journeys_are_valid():
    for jid, flow in SEED.flows.items():
        assert not [p for p in validate(flow, SEED) if p["level"] == "error"], jid
    assert platform_problems(SEED) == []


def test_balance_flow_says_exactly_what_the_code_says(container):
    report = flowtests.parity(SEED, container.bank, container.settings.demo_today, "balance")
    assert report["checked"] > 100 and report["differences"] == [], report["differences"][:3]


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


def test_shadow_mode_answers_with_the_code_and_records_the_comparison(ravi, container):
    content.use(_with_flow(mode="shadow"))
    ans, info = runtime.personal_answer(ravi, PersonalQuery(topic="balance"), "en", container.settings.demo_today)
    assert info["engine"] == "code" and info["shadow"]["same"] is True and "4521" in " ".join(ans.sentences)


def test_live_mode_answers_from_the_flow(ravi, container):
    today = container.settings.demo_today
    content.use(_with_flow(mode="live"))
    q = PersonalQuery(topic="balance", detail="available_only")
    ans, info = runtime.personal_answer(ravi, q, "hi", today)
    content.use(None)
    code, _ = runtime.personal_answer(ravi, q, "hi", today)
    assert info["engine"] == "flow" and ans.sentences == code.sentences and sorted(ans.fields) == sorted(code.fields)
    assert info["trace"][0]["capability"] == "account_balances"


def test_no_custom_intent_leaves_understanding_unchanged():
    system, schema, lenient = runtime.understanding_setup(SEED, UNDERSTAND_SYSTEM, UNDERSTAND_SCHEMA, UNDERSTAND_SCHEMA_LENIENT)
    assert system is UNDERSTAND_SYSTEM and schema is UNDERSTAND_SCHEMA and lenient is UNDERSTAND_SCHEMA_LENIENT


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


def test_custom_intents_reach_the_model_and_route_only_when_live():
    live = _custom("live")
    system, schema, lenient = runtime.understanding_setup(live, UNDERSTAND_SYSTEM, UNDERSTAND_SCHEMA, UNDERSTAND_SCHEMA_LENIENT)
    assert "branch_hours" in system and schema["properties"]["custom_intent"]["enum"] == ["branch_hours", "none"]
    assert "custom_intent" not in UNDERSTAND_SCHEMA["properties"]  # the shared schema is never changed in place
    u = Understanding("en", "general", "When does my branch open?", "", requests=[Request("general", "When does my branch open?")])
    info = runtime.apply_custom_intent(u, {"custom_intent": "branch_hours"}, live)
    assert info["routed"] and u.intent == "custom" and u.requests[0].personal["journey"] == "branch_hours"
    content.use(live)
    task = task_for(u.requests[0])
    assert task.handler == "flow" and task.access == "open"  # no bank data: no verification needed
    u2 = Understanding("en", "general", "x", "", requests=[Request("general", "x")])
    info = runtime.apply_custom_intent(u2, {"custom_intent": "branch_hours"}, _custom("shadow"))
    assert info["routed"] is False and u2.intent == "general"  # shadow: recognised and recorded, not routed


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
    parity = client.post("/api/v1/content/parity", json={"journey": "balance"}).json()
    assert parity["differences"] == []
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


def test_preview_catalogue_runs_hooked_flows_and_simulates_actions(container):
    draft = replace(_with_flow(mode="legacy"), preview=True)
    assert runtime.entry_flow(draft, "personal", {"topic": "balance"})["id"] == "balance"
    assert runtime.entry_flow(_with_flow(mode="legacy"), "personal", {"topic": "balance"}) is None
