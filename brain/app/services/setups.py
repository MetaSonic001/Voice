"""The setup a brain runs with: everything that changes speed or quality (LLM provider, models and reasoning effort,
speech providers, search runtime and vector store, prompt version). Every turn records its setup (`data.setup_id`) and
every eval run its setup, so results can be grouped by setup rather than by time window.

(The /bench page and its API that compared setups were removed on 10 Dec 2026: each call's "Speed & cost" tab on
/calls replaced them. The `benchmark_baseline` table from migration 012 stays, unused: migrations only add.)
"""

import hashlib
import json


def setup_of(settings, prompt_version: str) -> tuple[str, dict]:
    """The setup this brain runs with, and a short id for it. Effort is written as it is sent: AGENT_REASONING_EFFORT on
    Bedrock, LLM_EXTRA_BODY on another service (adapters/llm.py)."""
    effort = settings.agent_reasoning_effort
    if settings.llm_provider != "bedrock":
        effort = json.loads(settings.llm_extra_body or "{}").get("reasoning_effort")
    setup = {
        "llm_provider": settings.llm_provider,
        "agent_model": settings.agent_model or settings.answer_model, "agent_effort": (effort or "").strip().lower() or "model default",
        "stt": settings.stt_provider + (f" {settings.sarvam_stt_model}" if settings.stt_provider.startswith("sarvam") else ""),
        "tts": settings.tts_provider + (f" {settings.sarvam_tts_model}" if settings.tts_provider.startswith("sarvam") else ""),
        "search": f"{settings.search_provider} {settings.search_runtime} {settings.device}",
        "vector_store": settings.vector_store,
        "prompt_version": prompt_version,
    }
    if not settings.rerank:  # only when off, so every setup recorded before the switch keeps its id
        setup["rerank"] = "off"
    sid = hashlib.sha256(json.dumps(setup, sort_keys=True).encode()).hexdigest()[:10]
    return sid, setup
