"""Golden set: 105 product questions (English, Hindi, Hinglish) through the real pipeline, scored in code: the right
outcome, the right figures, the right source found (ADR 0002, 0039).

    python -m tests run golden                                   replay only (free); uncached questions are skipped
    python -m tests run golden --set mode=live --set max_live_calls=250     company laptop (Bedrock)

Scoring and the Markdown report are the brain's own EvalRunner (app/services/evals.py), so a run here and a run
recorded in eval_runs are the same thing. Cost modes as in packs_run.py.
"""

from __future__ import annotations

import asyncio
import time

from tests.conversation.packs_run import CACHE, Gate
from tests.kit import cli


async def main() -> None:
    run, params = cli.start("golden")
    from app.config import Settings
    from app.container import build
    from app.services.evals import load_golden, summarize

    live = params.get("mode") == "live"
    s = Settings(llm_replay_dir=CACHE, judge_mode="off")
    c = build(s, start_worker=False)
    replay = c.llm
    gate = Gate(replay.inner, live, int(params.get("max_live_calls") or 0))
    replay.inner = gate
    items = load_golden(s.test_packs_dir / "golden.yaml")
    only = [x.strip() for x in str(params.get("only") or "").split(",") if x.strip()]
    total = len([i for i in items if not only or i["id"] in only])
    run.progress(done=0, total=total, current="loading the brain")
    judged: list[dict] = []
    state = {"misses": replay.misses, "calls": gate.real_calls, "t": time.perf_counter(), "n": 0}

    def on_item(item: dict, row: dict) -> None:
        missed = replay.misses > state["misses"] and gate.real_calls == state["calls"]
        state.update(misses=replay.misses, calls=gate.real_calls)
        state["n"] += 1
        status = "skipped" if missed else "passed" if row["passed"] else "failed"
        why = ("live-call cap reached" if live else "not in the replay cache") if missed else "" if row["passed"] else \
            f"expected {', '.join(row['expect'])}, got {row['outcome']}" + ("" if row["facts_ok"] is not False else "; wrong or missing figure")
        if not missed:
            row["_has_sources"] = bool(item.get("sources"))
            judged.append(row)
        t = row.get("timings") or {}
        run.item(item["id"], status, name=item["q"], group=item.get("lang", "en"),
                 duration_ms=(time.perf_counter() - state["t"]) * 1000, message=why, outcome=row["outcome"],
                 expect=row["expect"], answer=row["answer"], facts_ok=row["facts_ok"], rank=row["rank"],
                 fused_rank=row["fused_rank"], trace_id=row["trace_id"],
                 stages={k: t.get(k) for k in ("understand_ms", "embed_ms", "dense_ms", "keyword_ms", "rerank_ms",
                                               "llm_ttft_ms", "llm_ms", "total_ms")})
        run.progress(done=state["n"], current=item["id"])
        state["t"] = time.perf_counter()
        print(f"{item['id']:30} {status.upper():8} {why}", flush=True)
        if run.cancelled():
            raise KeyboardInterrupt

    eval_id = c.evals.start("golden")
    try:
        await c.evals.run(eval_id, "golden", only=only or None, on_item=on_item)
    except KeyboardInterrupt:
        pass
    m = summarize(judged) if judged else {}
    o = m.get("overall") or {}
    run.data["metrics"] = {"pass_rate": o.get("pass_rate"), "outcome_accuracy": o.get("outcome_accuracy"),
                           "fact_accuracy": o.get("fact_accuracy"), "hit@1": o.get("hit@1"), "hit@5": o.get("hit@5"),
                           "mrr": o.get("mrr"), "judged": len(judged), "not_cached": state["n"] - len(judged),
                           "by_language": {k: {"pass_rate": v["pass_rate"], "n": v["n"]} for k, v in (m.get("by_language") or {}).items()},
                           "latency_ms": m.get("latency_ms"), "answered_total_ms": m.get("answered_total_ms"),
                           "eval_run": eval_id, "setup_id": c.conversation.setup_id}
    run.data["cost"] = {"mode": "live" if live else "replay", "live_llm_calls": gate.real_calls, "cache_hits": replay.hits,
                        "cap": int(params.get("max_live_calls") or 0) if live else 0, "tokens": gate.tokens}
    if m:
        run.gate("Errors", m.get("errors", 0), "= 0", m.get("errors", 0) == 0)
        if o.get("fact_accuracy") is not None:
            run.gate("Correct figures when answered", o["fact_accuracy"], ">= 95%", o["fact_accuracy"] >= 95)
    try:
        await c.close()
    except RuntimeError:
        pass
    run.finish("cancelled" if run.cancelled() else None)


if __name__ == "__main__":
    asyncio.run(main())
