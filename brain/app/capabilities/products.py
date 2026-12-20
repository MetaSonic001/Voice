"""Products department: knowledge-base search (rates, fees, eligibility, documents, features)."""

from app.capabilities.registry import Capability, Context, Result, register
from app.services.kbmeta import select_sources
from app.services.passages import usable_passages


async def kb_search(ctx: Context, args: dict) -> Result:
    """Search the bank's documents. Reuses the early search when it was for the same words (no second embedding)."""
    query = str(args.get("query") or "").strip() or ctx.question
    early = ctx.early_search
    if early is not None and early.covers(query):
        reranked = await early.result()
    else:
        reranked, _ = await ctx.retriever.search(query, query, ctx.timings)
    passages, why_none, notes = usable_passages(reranked, ctx.timings, ctx.settings)
    if passages:
        passages, source_notes = select_sources(f"{ctx.question} {query}", passages, ctx.settings.demo_today)
        notes["source_notes"] = source_notes
    if not passages:
        return Result(status="not_found", note={"query": query, "why": why_none or "no_usable_source", **notes})
    return Result(passages=passages, note={"query": query, **notes})


register(Capability(
    name="kb_search", department="products", access="public",
    what="Search the bank's documents when the passages you have don't answer a product question.",
    args='{"query": "<short English search words>"}', run=kb_search))
