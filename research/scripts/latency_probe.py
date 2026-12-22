"""Speed before and after a change, without paying for or waiting on the LLM. Free: no Bedrock, no Sarvam.

Two parts (repo root, ASCII only because PowerShell pipes it):

1. STORED: reads turns already saved in the database (real calls and test runs) and splits each reply into the LLM's time
   and ours. Safe while the brain runs.
     Get-Content research\\scripts\\latency_probe.py | docker compose exec -T brain python -
     ... exec -T -e SINCE_HOURS=24 brain python -          (default 48)

2. FIXED: 12 questions, 3 rounds, through the real turn path (PII check, search, database, checks) with a stand-in LLM
   that always starts after 600 ms. The same LLM time on every run, so any difference is our code or this machine.
   Loads the models a second time: stop the brain first.
     docker compose stop brain
     Get-Content research\\scripts\\latency_probe.py | docker compose run --rm --no-deps -T -e FIXED=1 brain python -
     docker compose start brain

Compare runs of the same part, on the same laptop only. Run FIXED twice and expect some spread before calling a change real.
"""

import asyncio
import os
import time

LLM_MS = 600
QUESTIONS = [
    "What is the FD rate for 2 years?", "What is the minimum balance for the AU Royale savings account?",
    "What is the processing fee for a gold loan?", "Do your credit cards come with airport lounge access?",
    "I want to know about home loans", "What is the minimum amount to open a fixed deposit?",
    "FD ka minimum tenure kitna hai?", "Mujhe personal loan chahiye, interest rate kya hai?",
    "Gold loan ke liye kya documents chahiye?",
    "\u0938\u0947\u0935\u093f\u0902\u0917\u094d\u0938 \u0905\u0915\u093e\u0909\u0902\u091f \u092e\u0947\u0902 \u092e\u093f\u0928\u093f\u092e\u092e \u092c\u0948\u0932\u0947\u0902\u0938 \u0915\u093f\u0924\u0928\u093e \u0939\u0948?",
    "\u092e\u0941\u091d\u0947 \u0939\u094b\u092e \u0932\u094b\u0928 \u0915\u0947 \u092c\u093e\u0930\u0947 \u092e\u0947\u0902 \u091c\u093e\u0928\u0928\u093e \u0939\u0948",
    "\u090f\u092b\u0921\u0940 \u092a\u0930 \u0915\u093f\u0924\u0928\u093e \u092c\u094d\u092f\u093e\u091c \u092e\u093f\u0932\u0924\u093e \u0939\u0948?",
]


def pct(values: list, q: float):
    values = sorted(v for v in values if isinstance(v, (int, float)))
    return round(values[min(len(values) - 1, int(q * len(values)))]) if values else None


def row(name: str, values: list) -> None:
    values = [v for v in values if isinstance(v, (int, float))]
    if values:
        print(f"  {name:<44} n {len(values):>4}   p50 {pct(values, .5):>6}   p95 {pct(values, .95):>6} ms")


def stored() -> None:
    import psycopg
    from psycopg.rows import dict_row

    hours = int(os.environ.get("SINCE_HOURS") or 48)
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        rows = conn.execute("SELECT outcome, data FROM traces WHERE created_at > now() - make_interval(hours => %s) "
                            "ORDER BY created_at", (hours,)).fetchall()
    print(f"STORED: {len(rows)} turns in the last {hours} hours")
    one, two, other, late = [], [], [], 0
    for r in rows:
        d = r["data"] or {}
        t, calls = d.get("timings") or {}, d.get("vaani_llm") or []
        first = t.get("first_reply_ms")
        if first is None or r["outcome"] in ("error", "interrupted"):
            continue
        if not calls or d.get("vaani_to_v1"):  # v1 answered, or code did with no LLM
            other.append((first, bool(d.get("vaani_to_v1")), t.get("understand_ms")))
            continue
        entry = {"first": first, "llm": calls[0].get("ttft_ms"), "total": t.get("total_ms"), "t": t, "voice": d.get("voice") or {}}
        (two if len(calls) > 1 else one).append(entry)
        if len(calls) > 1 and (d.get("vaani_search") or {}).get("ready") is False:
            late += 1
    every = one + two
    print("\nVaani turns (ms; 'ours' = first words minus the LLM's wait for its first token)")
    row("first words", [e["first"] for e in every])
    row("  LLM first token", [e["llm"] for e in every])
    row("  ours", [e["first"] - e["llm"] for e in every if isinstance(e["llm"], (int, float))])
    row("PII check", [e["t"].get("pii_ms") for e in every])
    row("wait for the early search", [e["t"].get("search_wait_ms") for e in every])
    row("search, whole", [e["t"].get("search_ms") for e in every])
    row("whole reply, one LLM call", [e["total"] for e in one])
    row("whole reply, two LLM calls", [e["total"] for e in two])
    print(f"  two LLM calls: {len(two)} of {len(every)} turns; {late} of them because the early search was not ready in time")
    print("\nTurns v1 or code answered")
    row("first words, code alone (no LLM)", [f for f, moved, u in other if not moved and not u])
    row("first words, v1 with its own LLM call", [f for f, moved, u in other if u])
    voice = [e["voice"] for e in every if e["voice"].get("input") == "speech"]
    if voice:
        print("\nLive voice (from the moment the caller stopped speaking)")
        row("turn decided to be over", [v.get("endpoint_ms") for v in voice])
        row("last words from speech-to-text", [v.get("stt_final_ms") for v in voice])
        row("first sound heard", [v.get("voice_to_voice_ms") for v in voice])
        held = [v.get("held") for v in voice if v.get("held")]
        print(f"  held by the word rule: {len(held)} of {len(voice)} turns "
              f"(caller went on: {held.count('continued')}, waited for nothing: {held.count('timeout')}); "
              f"Smart Turn fell back to silence: {sum(1 for v in voice if v.get('smart_turn_fallback_ms'))}")


class FixedLLM:
    """Always the same reply after the same wait. Any other LLM request is an error: this run must cost nothing."""

    async def stream(self, model, messages, meta, max_tokens=None, effort=None):
        meta.update(model="fixed", ttft_ms=LLM_MS, latency_ms=LLM_MS, prompt_tokens=0, completion_tokens=0, retries=0)
        await asyncio.sleep(LLM_MS / 1000)
        yield "@dept general\n@lang en\n"
        yield "This is a fixed reply for the speed test."

    async def json(self, *args, **kwargs):
        raise RuntimeError("latency_probe: this question went to v1")

    async def close(self) -> None:
        pass


async def measure(c, rounds: int = 3) -> list[dict]:
    from app.services.maintenance import delete_call

    out = []
    for n in range(rounds + 1):  # round 0 warms the models and is not counted
        for q in QUESTIONS:
            if hasattr(c.retriever, "_vectors_seen"):
                c.retriever._vectors_seen.clear()  # else rounds 2 and 3 reuse the question's vector
            sid = str(c.traces.create_session()["id"])
            t0, first, reply = time.perf_counter(), None, None
            async for event in c.conversation.turn(q, sid):
                if event.kind == "sentence" and first is None:
                    first = (time.perf_counter() - t0) * 1000
                if event.kind == "done":
                    reply = event.reply
            total = (time.perf_counter() - t0) * 1000
            if n:
                out.append({"first": first, "total": total, "error": reply is None or reply.outcome == "error",
                            "t": dict(reply.timings) if reply else {}})
            await asyncio.to_thread(delete_call, c.db, c.recordings.files, sid)
    return out


def report(rows: list[dict]) -> None:
    print(f"\nFIXED: {len(rows)} turns, stand-in LLM first token {LLM_MS} ms, errors {sum(r['error'] for r in rows)}")
    ok = [r for r in rows if not r["error"] and r["first"]]
    row("ours to first words (first words minus LLM)", [r["first"] - LLM_MS for r in ok])
    row("ours, whole turn", [r["total"] - LLM_MS for r in ok])
    row("PII check", [r["t"].get("pii_ms") for r in ok])
    row("wait for the early search", [r["t"].get("search_wait_ms") for r in ok])
    row("search, whole", [r["t"].get("search_ms") for r in ok])


async def fixed() -> None:
    from app.config import Settings
    from app.container import build

    s = Settings(judge_mode="off", record_calls=False, export_calls=False, agent_engine="vaani")
    c = build(s, start_worker=False, overrides={"llm": FixedLLM()})
    report(await measure(c))


if __name__ == "__main__":
    if os.environ.get("FIXED"):
        asyncio.run(fixed())
    else:
        stored()
