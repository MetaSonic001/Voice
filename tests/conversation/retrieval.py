"""Search only: every golden and website question that names its source goes through the brain's own search (bge-m3 vectors +
Postgres full-text, RRF, the reranker when there is a GPU) with the real knowledge base. No LLM, so it is free and
can run on every change to chunking, search settings or the knowledge base (ADR 0012).

    python -m tests run retrieval [--set k=6]

hit@k: the expected source is in the top k passages. MRR: 1 / its rank, averaged. The caller's words go to search as
they are, like the early search on a call. On a call the agent can search again in its own words, so these numbers are
a floor, and their change from run to run is what matters.
"""

from __future__ import annotations

import asyncio
import statistics
import time

from tests.kit import cli


def rank_of(hits, wanted: list[str]) -> int | None:
    for i, h in enumerate(hits, start=1):
        hay = f"{h.section_path} {h.document_title} {h.text}".lower()
        if any(w in hay for w in wanted):
            return i
    return None


def missing(c, wanted: list[str]) -> bool:
    """True when no document in this knowledge base holds the expected text: something to upload, not a search fault."""
    with c.db.connection() as conn:
        return not any(conn.execute("SELECT 1 FROM chunks WHERE active AND (section_path || ' ' || text) ILIKE %s LIMIT 1",
                                    (f"%{w.replace('%', chr(92) + '%')}%",)).fetchone() for w in wanted)


def line(n: int, total: int, item_id: str, ok: bool, rank: int | None, ms: float, message: str) -> str:
    return (f"{n:>3}/{total} {item_id:28} {'PASSED' if ok else 'FAILED'}  {f'rank {rank}' if rank else 'not found':<9} "
            f"{ms:6.0f} ms  {message}").rstrip()


async def main() -> None:
    run, params = cli.start("retrieval")
    from app.config import Settings
    from app.container import build
    from app.services.evals import load_golden

    k = int(params.get("k") or 6)
    s = Settings(judge_mode="off")
    names = ("golden", "website") if params.get("questions", "both") == "both" else (params["questions"],)
    items = [i | {"set": name} for name in names for i in load_golden(s.test_packs_dir / f"{name}.yaml") if i.get("sources")]
    run.progress(done=0, total=len(items), current="loading the search models")
    print(f"{len(items)} questions, search only (no LLM, free). Loading the search models, about a minute ...", flush=True)
    c = build(s, start_worker=False)
    ranks, fused_ranks, ms, absent = [], [], [], 0
    for n, item in enumerate(items):
        if run.cancelled():
            break
        timings: dict = {}
        t = time.perf_counter()
        reranked, fused = await c.retriever.search(item["q"], item["q"], timings)
        took = (time.perf_counter() - t) * 1000
        wanted = [w.lower() for w in item["sources"]]
        r, fr = rank_of(reranked, wanted), rank_of(fused, wanted)
        ranks.append(r)
        fused_ranks.append(fr)
        ms.append(took)
        ok = r is not None and r <= k
        top = reranked[0] if reranked else None
        message = "" if ok else f"found at rank {r}" if r else "expected source not found"
        if r is None and missing(c, wanted):
            absent += 1
            message = f"not in the knowledge base: no document holds {' or '.join(item['sources'])}"
        print(line(n + 1, len(items), item["id"], ok, r, took, message), flush=True)
        run.item(item["id"], "passed" if ok else "failed", name=item["q"], group=f"{item['set']} {item.get('lang', 'en')}", duration_ms=took,
                 message=message,
                 rank=r, fused_rank=fr, expected=item["sources"],
                 top=f"{top.document_title} › {top.section_path}" if top else None,
                 stages={x: timings.get(x) for x in ("embed_ms", "dense_ms", "keyword_ms", "rerank_ms")})
        run.progress(done=n + 1, current=item["id"])

    def hit(rs, n):
        return round(100 * sum(r is not None and r <= n for r in rs) / len(rs), 1) if rs else None

    run.data["metrics"] = {
        f"hit@{k}": hit(ranks, k), "hit@1": hit(ranks, 1), "hit@3": hit(ranks, 3),
        "mrr": round(statistics.mean(1 / r if r else 0 for r in ranks), 3) if ranks else None,
        **{f"hit@{k}_{name}": hit([r for r, i in zip(ranks, items, strict=False) if i["set"] == name], k) for name in names},
        "hit@k_before_rerank": hit(fused_ranks, k), "questions": len(ranks), "not_in_knowledge_base": absent,
        "search_ms_p50": round(sorted(ms)[len(ms) // 2]) if ms else None,
        "search_ms_p95": round(sorted(ms)[min(len(ms) - 1, int(0.95 * len(ms)))]) if ms else None,
        "reranker": c.retriever.reranker.name, "embedder": c.retriever.embedder.name,
    }
    run.data["cost"] = {"mode": "free", "live_llm_calls": 0}
    try:
        await c.close()
    except RuntimeError:
        pass
    run.finish("cancelled" if run.cancelled() else "passed")  # a measurement: compare runs, no pass/fail line yet
    m = run.data["metrics"]
    print(f"\nFound in the top {k}: {sum(r is not None and r <= k for r in ranks)} of {len(ranks)} ({m[f'hit@{k}']}%). "
          f"Not in the knowledge base: {absent}. Search time: typical {m['search_ms_p50']} ms, slow {m['search_ms_p95']} ms.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
