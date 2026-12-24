"""Per-call metrics for the call record (/calls): how fast each turn was, where the time went, tokens, cost, interruptions.

Everything here is computed from what each turn already stores (traces.data: the brain's `timings`, the voice engine's
`voice` timings, the LLM usage of `understand_llm` / `answer_llm`, the bank calls) and from the call's events. No new
measurement and nothing on the call's path: the numbers are worked out when the record is opened.

Where the time went is decided in code, not by the LLM judge: the stages are measured, so code knows exactly which one
was slowest; a model asked "why was it slow" can only guess.

Stages of one spoken turn (both voice engines):

  caller stops ──endpoint──> turn decided ──brain: understand, search / bank, answer──> first sentence ready
              └─stt (final words; runs alongside the endpoint wait in Pipecat)        └──voice out──> caller hears audio

"Voice out" (text-to-speech first audio + the audio path) is not measured on its own: it is what remains of the time to
first audio after the measured stages, so it is marked as an estimate.
"""

from statistics import median

# stage key -> what the call record calls it
STAGES = {
    "endpoint_ms": "End-of-speech wait (VAD + turn detection)",
    "pii_ms": "PII model (runs alongside the history load)",
    "stt_ms": "Speech to text (final words; in Pipecat inside the end-of-speech wait, not counted twice)",
    "understand_ms": "Understanding (LLM)",
    "search_ms": "Knowledge search (embedding, vector + keyword search, reranking)",
    "bank_ms": "Bank systems (tools)",
    "llm_ttft_ms": "Answer LLM: first token",
    "voice_out_ms": "Voice out: text-to-speech first audio + audio path (estimate)",
}
TARGET_FIRST_AUDIO_MS = 1000  # the target the owner set: the caller hears the reply within a second


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _usage(meta: dict | None) -> dict:
    """Tokens billed for one LLM step. A hedged request (adapters/bedrock.py) also paid for the second copy's input,
    counted here as uncached prompt tokens (the most it can cost; its output was stopped when the other copy won)."""
    meta = meta or {}
    usage = {k: int(meta.get(k) or 0) for k in ("prompt_tokens", "completion_tokens", "cache_read_tokens")}
    usage["prompt_tokens"] += int(meta.get("hedge_prompt_tokens") or 0)
    return usage


def turn_metrics(data: dict) -> dict:
    """One turn: its measured stages, time to first audio, the slowest stage, tokens and fallbacks."""
    timings, voice = data.get("timings") or {}, data.get("voice") or {}
    pick = lambda k: _num(voice.get(k)) if _num(voice.get(k)) is not None else _num(timings.get(k))  # noqa: E731
    stages: dict[str, float] = {}
    for key in ("endpoint_ms", "stt_ms", "pii_ms", "understand_ms", "bank_ms", "llm_ttft_ms"):
        if (v := pick(key)) is not None:
            stages[key] = v
    # The whole search step as the caller waited for it (its parallel parts counted once; a timed-out vector step
    # counted up to the timeout). Older turns stored only the parts: embedding + reranking.
    search = _num(timings.get("search_ms")) or sum(v for k in ("embed_ms", "rerank_ms") if (v := _num(timings.get(k))) is not None)
    if search:
        stages["search_ms"] = search
    first_reply = _num(timings.get("first_reply_ms"))
    first_audio = _num(voice.get("voice_to_voice_ms"))
    if first_audio is not None and first_reply is not None:
        # Pipecat transcribes while it waits for the end of the turn, so its STT is inside the endpoint wait
        before = stages.get("endpoint_ms", 0) + (0 if (voice.get("engine") or timings.get("engine")) == "pipecat"
                                                 else stages.get("stt_ms", 0))
        stages["voice_out_ms"] = max(0.0, first_audio - before - first_reply)
    # Pipecat: speech to text runs inside the end-of-speech wait (both are timed from when the caller stopped), so it
    # is shown but not counted again in the slowest stage or the time shares.
    overlapping = ["stt_ms"] if (voice.get("engine") or timings.get("engine")) == "pipecat" else []
    counted = {k: v for k, v in stages.items() if k not in overlapping}
    slowest = max(counted, key=counted.get) if counted else None
    llm = {name: _usage(data.get(f"{name}_llm")) for name in ("understand", "answer") if data.get(f"{name}_llm")}
    if data.get("vaani_llm"):  # Vaani (ADR 0006): one or two calls a turn, each counted (cost and cache share)
        calls = [_usage(m) for m in data["vaani_llm"] if isinstance(m, dict)]
        llm["agent"] = {k: sum(c[k] for c in calls) for k in ("prompt_tokens", "completion_tokens", "cache_read_tokens")}
    fallbacks = [f"{name}: {why}" for name in ("understand", "answer")
                 for why, on in (("fallback model", (data.get(f"{name}_llm") or {}).get("fallback_for")),
                                 ("schema repaired", (data.get(f"{name}_llm") or {}).get("schema_repair")))
                 if on]
    bank = [c for c in data.get("bank_calls") or [] if isinstance(c, dict)]
    return {
        "first_audio_ms": first_audio,  # caller stops -> caller hears the reply (spoken turns only)
        "first_reply_ms": first_reply,  # brain: turn start -> first sentence ready (every turn, typed ones too)
        "stages": stages, "slowest": slowest, "overlapping": overlapping,
        "tokens": llm, "fallbacks": fallbacks,
        "early_understanding": bool((data.get("understand_llm") or {}).get("early")),  # read while the caller paused
        "hedged": sum(1 for name in ("understand", "answer") if (data.get(f"{name}_llm") or {}).get("hedged"))
        + sum(1 for m in data.get("vaani_llm") or [] if isinstance(m, dict) and m.get("hedged")),
        "tool_calls": len(bank), "tool_ms": [c.get("ms") for c in bank if _num(c.get("ms")) is not None],
        "spoken_chars": len(data.get("answer_text") or ""),
    }


def _stats(values: list[float]) -> dict | None:
    if not values:
        return None
    s = sorted(values)
    return {"p50": round(median(s)), "p90": round(s[min(len(s) - 1, int(0.9 * len(s)))]), "max": round(s[-1]), "n": len(s)}


def call_metrics(turns: list[dict], events: list[dict], prices: dict | None = None) -> dict:
    """The whole call: per-turn metrics plus the call's summary. `turns` are trace rows (with `data`), oldest first."""
    prices = prices or {}
    per_turn = []
    for t in turns:
        data = dict(t.get("data") or {})
        data["answer_text"] = t.get("answer") or ""
        per_turn.append({"id": t.get("id"), **turn_metrics(data)})
    replies = len(per_turn)
    interruptions = sum(1 for e in events if e.get("kind") == "interrupted")
    errors = sum(1 for e in events if e.get("kind") == "error")
    tokens = {k: sum(m["tokens"].get(name, {}).get(k, 0) for m in per_turn for name in ("understand", "answer", "agent"))
              for k in ("prompt_tokens", "completion_tokens", "cache_read_tokens")}
    first_audio = [m["first_audio_ms"] for m in per_turn if m["first_audio_ms"] is not None]
    stage_totals = {k: sum(m["stages"].get(k, 0) for m in per_turn if k not in m.get("overlapping", ())) for k in STAGES}
    spoken_turns = [m for m in per_turn if m["first_audio_ms"] is not None]
    slowest_counts: dict[str, int] = {}
    for m in spoken_turns:
        if m["slowest"]:
            slowest_counts[m["slowest"]] = slowest_counts.get(m["slowest"], 0) + 1
    cost = _cost(tokens, sum(m["spoken_chars"] for m in per_turn),
                 sum(float((t.get("data") or {}).get("voice", {}).get("utterance_ms") or 0) for t in turns), prices)
    return {
        "turns": per_turn,
        "summary": {
            "replies": replies,
            "first_audio": _stats(first_audio),
            "first_audio_under_target_pct": round(100 * sum(v < TARGET_FIRST_AUDIO_MS for v in first_audio) / len(first_audio))
            if first_audio else None,
            "target_ms": TARGET_FIRST_AUDIO_MS,
            "first_reply": _stats([m["first_reply_ms"] for m in per_turn if m["first_reply_ms"] is not None]),
            "answer_first_token": _stats([m["stages"]["llm_ttft_ms"] for m in per_turn if "llm_ttft_ms" in m["stages"]]),
            "stages": {k: _stats([m["stages"][k] for m in per_turn if k in m["stages"]]) for k in STAGES},
            "time_share_pct": _shares(stage_totals),
            "slowest_stage_counts": slowest_counts,
            "interruptions": interruptions,
            "interruption_rate_pct": round(100 * interruptions / replies) if replies else None,
            "tool_calls": sum(m["tool_calls"] for m in per_turn),
            "tool_latency": _stats([float(v) for m in per_turn for v in m["tool_ms"]]),
            "fallbacks": sum(len(m["fallbacks"]) for m in per_turn),
            "early_understanding": sum(m["early_understanding"] for m in per_turn),
            "hedged": sum(m["hedged"] for m in per_turn),  # LLM requests sent twice because Bedrock was slow to start
            "errors": errors,
            "tokens": tokens,
            "cost": cost,
        },
        "labels": STAGES,
    }


def _shares(totals: dict[str, float]) -> dict[str, int]:
    whole = sum(totals.values())
    return {k: round(100 * v / whole) for k, v in totals.items() if v} if whole else {}


def _cost(tokens: dict, spoken_chars: int, caller_speech_ms: float, prices: dict) -> dict:
    """Rupees, from the prices in settings. A price of 0 means "not set": that part is left out and listed."""
    parts = {
        "llm_input": max(0, tokens["prompt_tokens"] - tokens["cache_read_tokens"]) / 1e6 * prices.get("llm_input_per_m", 0)
        + tokens["cache_read_tokens"] / 1e6 * prices.get("llm_cached_input_per_m", 0),
        "llm_output": tokens["completion_tokens"] / 1e6 * prices.get("llm_output_per_m", 0),
        "tts": spoken_chars / 1000 * prices.get("tts_per_1k_chars", 0),
        "stt": caller_speech_ms / 3_600_000 * prices.get("stt_per_hour", 0),
    }
    missing = [k for k, p in (("llm_input", "llm_input_per_m"), ("llm_output", "llm_output_per_m"),
                              ("tts", "tts_per_1k_chars"), ("stt", "stt_per_hour")) if not prices.get(p)]
    return {"inr": round(sum(parts.values()), 4), "parts": {k: round(v, 4) for k, v in parts.items()},
            "prices_not_set": missing}
