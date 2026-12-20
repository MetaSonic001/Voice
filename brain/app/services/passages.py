"""Which search passages are good enough to answer from: one rule for both conversation engines (v1 and Vaani).

With the reranker (GPU): its score decides. Without it (CPU): the closest passage by meaning (embedding similarity)
decides. When the search vector came too late (SEARCH_TIMEOUT_S), there is no similarity score: the keyword hits are
passed on and the answer step says it has no answer if they don't fit (the figure check still applies).
"""

from app.domain import Hit


def usable_passages(reranked: list[Hit], timings: dict, s) -> tuple[list[Hit], str | None, dict]:
    """(passages, why none: "search_timeout" | "low_relevance" | None, notes for the trace)."""
    n_context = s.context_chunks if s.rerank else s.context_chunks_rrf
    context = [h for h in reranked[:n_context] if (h.rerank_score or 0) >= s.min_rerank_score * 0.5]
    notes: dict = {}
    if s.rerank:
        weak = not context or (reranked[0].rerank_score or 0) < s.min_rerank_score
    elif timings.get("dense_timeout"):
        # Keyword hits only. Refusing at once here lost answers keyword search had found (call 1ffce1c0).
        notes.update(reranker="off", keyword_only=True)
        weak = not context
    else:
        closest = max((h.dense_score or 0 for h in context), default=0.0)
        notes.update(reranker="off", closest_dense=round(closest, 4))
        weak = not context or closest < s.min_dense_score
    if weak:
        return [], ("search_timeout" if timings.get("dense_timeout") else "low_relevance"), notes
    return context, None, notes
