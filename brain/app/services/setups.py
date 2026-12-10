"""The setup a brain runs with: everything that changes speed or quality (LLM provider, models and reasoning effort,
speech providers, search runtime and vector store, prompt version). Every turn records its setup (`data.setup_id`) and
every eval run its setup, so results can be grouped by setup rather than by time window.

(The /bench page and its API that compared setups were removed on 10 Dec 2026: each call's "Speed & cost" tab on
/calls replaced them. The `benchmark_baseline` table from migration 012 stays, unused: migrations only add.)
"""

import hashlib
import json


def setup_of(settings, prompt_version: str) -> tuple[str, dict]:
    """The setup this brain runs with, and a short id for it. Effort is the level asked for; on Groq's gpt-oss "none"
    is sent as low (adapters/llm.py), so it is written as it is sent."""
    groq = settings.llm_provider != "bedrock"

    def effort(level: str) -> str:
        level = (level or "").strip().lower() or "model default"
        return "low" if groq and level not in ("low", "medium", "high") else level

    setup = {
        "llm_provider": settings.llm_provider,
        "understand_model": settings.understand_model, "understand_effort": effort(settings.understand_reasoning_effort),
        "answer_model": settings.answer_model, "answer_effort": effort(settings.answer_reasoning_effort),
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
