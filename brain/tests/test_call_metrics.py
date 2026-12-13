"""Per-call metrics on /calls (services/call_metrics.py) and the PII model hook (adapters/pii_model.py's port)."""

from app.services.call_metrics import call_metrics, turn_metrics


def _turn(i, timings, voice=None, understand=None, answer=None, bank=None, text="Your FD rate is 7.1%."):
    data = {"timings": timings, "voice": voice or {}, "bank_calls": bank or []}
    if understand:
        data["understand_llm"] = understand
    if answer:
        data["answer_llm"] = answer
    return {"id": f"t{i}", "answer": text, "data": data}


def test_a_pipecat_turn_splits_its_time_into_stages_and_names_the_slowest():
    m = turn_metrics({"timings": {"first_reply_ms": 900, "understand_ms": 700, "embed_ms": 40, "rerank_ms": 0,
                                  "llm_ttft_ms": 150},
                      "voice": {"engine": "pipecat", "endpoint_ms": 300, "stt_ms": 250, "voice_to_voice_ms": 1500}})
    assert m["first_audio_ms"] == 1500
    assert m["stages"]["search_ms"] == 40
    # Pipecat's STT runs during the endpoint wait: voice out = 1500 - 300 - 900
    assert m["stages"]["voice_out_ms"] == 300
    assert m["slowest"] == "understand_ms"


def test_the_builtin_engine_counts_stt_after_the_endpoint_wait():
    m = turn_metrics({"timings": {"first_reply_ms": 500},
                      "voice": {"endpoint_ms": 700, "stt_ms": 300, "voice_to_voice_ms": 1800}})
    assert m["stages"]["voice_out_ms"] == 300  # 1800 - 700 - 300 - 500


def test_the_call_summary_counts_interruptions_tokens_tools_fallbacks_and_the_target():
    turns = [
        _turn(1, {"first_reply_ms": 600}, {"voice_to_voice_ms": 900, "utterance_ms": 2000},
              understand={"prompt_tokens": 1000, "completion_tokens": 50, "cache_read_tokens": 800},
              bank=[{"name": "cbs", "ms": 120}]),
        _turn(2, {"first_reply_ms": 1400, "llm_ttft_ms": 400}, {"voice_to_voice_ms": 2100},
              understand={"prompt_tokens": 1200, "completion_tokens": 60, "cache_read_tokens": 0,
                          "fallback_for": "primary-model"},
              answer={"prompt_tokens": 2000, "completion_tokens": 100, "cache_read_tokens": 0}),
    ]
    events = [{"kind": "interrupted"}, {"kind": "call_started"}]
    prices = {"llm_input_per_m": 100.0, "llm_output_per_m": 400.0, "tts_per_1k_chars": 2.0}
    m = call_metrics(turns, events, prices)["summary"]
    assert m["replies"] == 2 and m["interruptions"] == 1 and m["interruption_rate_pct"] == 50
    assert m["first_audio"]["max"] == 2100 and m["first_audio_under_target_pct"] == 50
    assert m["tokens"] == {"prompt_tokens": 4200, "completion_tokens": 210, "cache_read_tokens": 800}
    assert m["tool_calls"] == 1 and m["tool_latency"]["p50"] == 120
    assert m["fallbacks"] == 1
    # (4200 - 800) / 1e6 * 100 + 210 / 1e6 * 400 + 42 chars / 1000 * 2; cached input and STT prices not set
    assert abs(m["cost"]["inr"] - (0.34 + 0.084 + 0.084)) < 1e-3
    assert set(m["cost"]["prices_not_set"]) == {"stt"}


def test_a_typed_chat_has_no_audio_numbers_but_still_reports_brain_time():
    m = call_metrics([_turn(1, {"first_reply_ms": 300, "input": "typed"})], [])["summary"]
    assert m["first_audio"] is None and m["first_audio_under_target_pct"] is None
    assert m["first_reply"]["p50"] == 300


def test_the_call_record_carries_its_metrics(client):
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    client.post("/api/v1/ask", json={"question": "What is the minimum balance for a savings account?", "session_id": sid})
    record = client.get(f"/api/v1/calls/{sid}").json()
    assert record["metrics"]["summary"]["replies"] == 1
    assert record["metrics"]["turns"][0]["first_reply_ms"] is not None


class _Masker:
    def __init__(self, fail=False):
        self.fail, self.seen = fail, []

    def mask(self, text, voice=False):
        if self.fail:
            raise RuntimeError("PII model failed")
        self.seen.append((text, voice))
        return text.replace("Rahul Mehta", "[NAME_1]")


async def test_the_pii_model_masks_what_is_stored_and_sent_to_the_llm(client, container):
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    container.conversation.masker = masker = _Masker()
    try:
        await container.conversation.ask("Hello, this is Rahul Mehta. What is the FD rate?", sid)
    finally:
        container.conversation.masker = None
    assert masker.seen == [("Hello, this is Rahul Mehta. What is the FD rate?", False)]
    stored = container.traces.history(sid, 5)[-1]["question"]
    assert "Rahul" not in stored and "[NAME_1]" in stored


async def test_when_the_pii_model_fails_the_llm_is_not_called(client, container):
    sid = client.post("/api/v1/sessions", json={}).json()["id"]
    calls = []
    real = container.conversation.llm.json

    async def spy(*a, **k):
        calls.append(1)
        return await real(*a, **k)

    container.conversation.masker, container.conversation.llm.json = _Masker(fail=True), spy
    try:
        reply = await container.conversation.ask("What is the FD rate?", sid)
    finally:
        container.conversation.masker, container.conversation.llm.json = None, real
    assert reply.outcome == "error" and reply.route == "handoff" and not calls


def test_pipecat_stt_is_not_counted_twice_in_the_time_shares():
    """Live call 734c0db0: end-of-speech 68% + STT 19% - but in Pipecat the STT runs inside the end-of-speech wait."""
    turns = [_turn(1, {"first_reply_ms": 300, "understand_ms": 200},
                   {"engine": "pipecat", "endpoint_ms": 2000, "stt_ms": 1900, "voice_to_voice_ms": 2600})]
    m = call_metrics(turns, [])
    shares = m["summary"]["time_share_pct"]
    assert "stt_ms" not in shares and m["turns"][0]["slowest"] == "endpoint_ms"
    assert m["summary"]["stages"]["stt_ms"]["p50"] == 1900  # still shown on its own


def test_the_whole_search_step_is_used_when_recorded():
    m = turn_metrics({"timings": {"search_ms": 3100, "embed_ms": 0, "search_timeout_ms": 3000}, "voice": {}})
    assert m["stages"]["search_ms"] == 3100
