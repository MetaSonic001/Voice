"""A setup id per brain configuration: turns and eval runs are grouped by it."""

from types import SimpleNamespace

from app.services.setups import setup_of


def _settings(**kw):
    base = dict(llm_provider="bedrock", agent_model="", answer_model="in.openai.gpt-5.6-luna",
                agent_reasoning_effort="none", stt_provider="sarvam",
                sarvam_stt_model="saaras:v4", tts_provider="sarvam", sarvam_tts_model="bulbul:v4-flash",
                search_provider="local", search_runtime="torch", device="auto", vector_store="pgvector", rerank=True)
    return SimpleNamespace(**(base | kw))


def test_a_setup_change_is_a_new_group_and_groq_effort_is_written_as_sent():
    a, setup = setup_of(_settings(), "v1")
    assert setup["agent_effort"] == "none" and len(a) == 10
    assert setup_of(_settings(), "v1")[0] == a  # same setup, same id
    assert setup_of(_settings(agent_reasoning_effort="low"), "v1")[0] != a  # effort change = new setup
    assert setup_of(_settings(), "v2")[0] != a  # prompt change = new setup
    _, groq = setup_of(_settings(llm_provider="openai", agent_reasoning_effort="none"), "v1")
    assert groq["agent_effort"] == "low"  # gpt-oss on Groq has no "none": it is sent as low
