"""A setup id per brain configuration: turns and eval runs are grouped by it."""

from types import SimpleNamespace

import pytest

from app.adapters.llm import LLMError, OpenAICompatibleLLM
from app.config import Settings
from app.services.setups import setup_of


def _settings(**kw):
    base = dict(llm_provider="bedrock", agent_model="", answer_model="in.openai.gpt-5.6-luna",
                agent_reasoning_effort="none", stt_provider="sarvam",
                sarvam_stt_model="saaras:v4", tts_provider="sarvam", sarvam_tts_model="bulbul:v4-flash",
                search_provider="local", search_runtime="torch", device="auto", vector_store="pgvector", rerank=True)
    return SimpleNamespace(**(base | kw))


def test_a_setup_change_is_a_new_group_and_effort_is_written_as_sent():
    a, setup = setup_of(_settings(), "v1")
    assert setup["agent_effort"] == "none" and len(a) == 10
    assert setup_of(_settings(), "v1")[0] == a  # same setup, same id
    assert setup_of(_settings(agent_reasoning_effort="low"), "v1")[0] != a  # effort change = new setup
    assert setup_of(_settings(), "v2")[0] != a  # prompt change = new setup
    other = _settings(llm_provider="openai", agent_reasoning_effort="none", llm_extra_body='{"reasoning_effort": "low"}')
    assert setup_of(other, "v1")[1]["agent_effort"] == "low"  # another service gets LLM_EXTRA_BODY, not our effort setting


def test_the_defaults_are_bedrock_luna_and_sarvam():
    fields = Settings.model_fields
    assert (fields["llm_provider"].default, fields["stt_provider"].default) == ("bedrock", "sarvam_realtime")
    assert fields["answer_model"].default == fields["judge_model"].default == "in.openai.gpt-5.6-luna"
    assert fields["llm_base_url"].default == ""  # no other service is built in
    with pytest.raises(LLMError, match="LLM_BASE_URL"):
        OpenAICompatibleLLM("", "")
