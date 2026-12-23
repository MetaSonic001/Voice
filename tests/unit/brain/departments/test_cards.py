"""Cards department (app/departments/cards): the model's arguments become v1's card request; the action runs only
through v1's card journey (confirmation line, pending "yes"), never by itself."""

import asyncio
from types import SimpleNamespace

import pytest

from app.agent.capabilities import Context
from app.config import Settings
from app.departments.cards.actions import card_action, request

pytestmark = [pytest.mark.unit, pytest.mark.brain]


@pytest.mark.parametrize("args,expected", [
    ({"type": "block", "card": "debit", "block": "temporary"},
     {"type": "block", "card": "debit", "block": "temporary", "card_last4": ""}),
    ({"type": "Unblock", "last4": "ending 4455"}, {"type": "unblock", "card": "", "card_last4": "4455"}),
    ({"type": "controls", "card": "debit", "international": "on", "atm": "OFF", "pos": "maybe"},
     {"type": "controls", "international": "on", "atm": "off"}),
    ({"type": "increase_limit", "card": "credit"}, {"type": "other", "department": "credit_cards"}),
    ({"type": "block", "card": "platinum", "block": "forever"}, {"card": "", "block": ""}),  # unknown values: dropped
])
def test_the_models_arguments_become_v1s_card_request(args, expected):
    req = request(args)
    assert {k: req.get(k) for k in expected} == expected
    assert "pos" not in req or req["pos"] in ("on", "off")


class FakeJourneys:
    def __init__(self):
        self.asked = []

    def action(self, session_id, customer, req, lang):
        self.asked.append((session_id, req, lang))
        return SimpleNamespace(sentences=["Shall I temporarily block your debit card ending 4455?"], outcome="confirm",
                               pending={"kind": "action", "plan": {}}, data={})


def test_the_action_is_planned_by_v1_and_left_waiting_for_a_yes():
    j = FakeJourneys()
    ctx = Context(question="block my card", settings=Settings(), customer=object(), session_id="s1", lang="en",
                  journeys=j)
    result = asyncio.run(card_action(ctx, {"type": "block", "card": "debit", "block": "temporary"}))
    assert result.step.sentences == ["Shall I temporarily block your debit card ending 4455?"]
    assert result.step.outcome == "confirm" and result.step.pending["kind"] == "action"
    assert j.asked[0][1]["type"] == "block" and j.asked[0][0] == "s1"


def test_no_verified_session_means_nothing_runs():
    j = FakeJourneys()
    ctx = Context(question="block my card", settings=Settings(), customer=None, session_id="s1", journeys=j)
    result = asyncio.run(card_action(ctx, {"type": "block"}))
    assert result.status == "unavailable" and not j.asked


# ── a block because the card is out of the caller's hands is fraud, however the model filed it ──

@pytest.mark.parametrize("reason,name", [("lost", "report_fraud"), ("stolen", "report_fraud"), ("not with me", "report_fraud"),
                                         ("other", "card_action"), ("", "card_action")])
def test_a_block_the_model_files_for_a_lost_card_goes_to_fraud(reason, name):
    from app.agent import policy
    from app.agent.protocol import Header

    header = Header(department="cards", capability="card_action", args={"type": "block", "card": "debit", "reason": reason})
    policy.reroute(header, "", Settings())
    assert header.capability == name and header.args["card"] == "debit"
    assert policy.decide(header, True, Settings()).department == ("fraud" if name == "report_fraud" else "cards")
