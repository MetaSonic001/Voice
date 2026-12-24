"""Every Vaani department (ADR 0006) is complete: a manifest, a playbook, capabilities that exist, a team that exists.
A new department passes these without new tests here; its own behaviour gets its own test file next to this one."""

import pytest

from app.agent import departments, policy, prompt
from app.agent.capabilities import REGISTRY
from app.config import Settings
from app.services.content import current, read_seed

pytestmark = [pytest.mark.unit, pytest.mark.brain]

ALL = departments.all_departments()


def test_every_department_of_the_domain_map_is_there():
    assert list(ALL) == ["deposits", "cards", "loans", "payments", "fraud", "digital", "investments", "sales", "priority", "general"]


@pytest.mark.parametrize("name", list(ALL))
def test_a_department_is_complete(name):
    d = ALL[name]
    assert d.about and d.capabilities
    assert set(d.capabilities) <= set(REGISTRY), f"{name} lists a capability nobody registered"
    assert d.team in read_seed()["settings"]["departments"], f"{name}: the bank has no team {d.team!r}"
    assert current().prompts.get(f"dept_{name}"), f"brain/content/departments/{name}/playbook.md is missing"


def test_every_capability_belongs_to_a_department():
    assert {c for d in ALL.values() for c in d.capabilities} == set(REGISTRY)


def test_the_static_prompt_has_every_playbook_and_capability_once():
    text = prompt.static_system()
    for name in ALL:
        assert text.count(f"{name.upper()} PLAYBOOK") == 1
        assert f"- {name}: " in text
    for cap in (c for c in REGISTRY if REGISTRY[c].what):  # one without a line is listed only when it is in use
        assert text.count(f"- {cap} (") == 1
    assert "[[" not in text  # every placeholder filled


def test_a_department_switched_off_leaves_the_prompt():
    text = prompt.static_system(policy.enabled(Settings(agent_disabled="cards")))
    assert "CARDS PLAYBOOK" not in text and "- card_action (" not in text and "- cards: " not in text
    assert "DEPOSITS PLAYBOOK" in text and "- kb_search (" in text


# The prompt budget (ADR 0006, "Prompt size"). Tokens are estimated from characters: 4.4 characters a token, measured
# against a provider's cached count on 21 Dec (13,697 characters = ~3,100 tokens). When this fails, don't raise the number:
# read the ADR section and decide whether to send only the current department's playbook.
CHARS_PER_TOKEN = 4.4
BUDGET_TOKENS = 6000


def test_the_system_message_stays_within_its_budget():
    tokens = len(prompt.static_system()) / CHARS_PER_TOKEN
    assert tokens <= BUDGET_TOKENS, (
        f"system message ~{tokens:.0f} tokens, budget {BUDGET_TOKENS}: see ADR 0006 'Prompt size' before raising it")
