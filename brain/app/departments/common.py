"""Capabilities every department may use: knowledge-base search and the start of the security check.

kb_search: one embedding per turn. The early search already embeds the caller's words; the search model runs one
query at a time (a lock in adapters/models.py), so a second embedding of the model's search words queued behind the
first and, on a busy CPU, ran past SEARCH_TIMEOUT_S: every product answer of office A2 (21 Dec) came from keyword
search alone. Now the meaning side reuses the caller's vector (cached by the retriever) and only the keyword side uses
the model's words.

verify: the agent runs the keypad step itself (it needs the session, not a Result), so `run` is never called; the
entry is here so the model sees it in the one list and policy treats it like every other capability.
"""

import asyncio

from app.agent.capabilities import Capability, Context, Result, register
from app.agent.departments import more_passages
from app.services.kbmeta import select_sources
from app.services.passages import usable_passages
from app.services.retrieval import rrf_fuse, without_reranker


async def _search(ctx: Context, query: str) -> tuple[list, dict]:
    """(ranked hits, the timings of this search). Never a second embedding beside the early one."""
    early = ctx.early_search
    if early is None:
        own: dict = {}
        reranked, _ = await ctx.retriever.search(query, query, own)
        return reranked, own
    try:
        first = await early.result()  # already running since the caller's words arrived
    except Exception:  # noqa: BLE001 - a failed early search: search again below
        first = None
    if first is not None and early.covers(query):
        return first, ctx.timings
    own = {}
    if ctx.timings.get("dense_timeout"):  # the caller's vector never came in time: keywords only, no second wait
        keyword = await asyncio.to_thread(ctx.retriever.keyword, query, ctx.settings.keyword_k)
        own["dense_timeout"] = True
        return without_reranker(rrf_fuse([], keyword)[: ctx.settings.rerank_candidates]), own
    reranked, _ = await ctx.retriever.search(early.text, query, own)  # vector: cached; keywords: the model's words
    return reranked, own


async def kb_search(ctx: Context, args: dict) -> Result:
    """Search the bank's documents. Reuses the early search when it was for the same words."""
    query = str(args.get("query") or "").strip() or ctx.question
    reranked, timings = await _search(ctx, query)
    if timings is not ctx.timings:
        ctx.timings.update({f"kb_{k}": v for k, v in timings.items()})
    passages, why_none, notes = usable_passages(reranked, timings, ctx.settings)
    if passages:
        passages, source_notes = select_sources(f"{ctx.question} {query}", passages, ctx.settings.demo_today)
        added, _ = select_sources(ctx.question, more_passages(ctx.question, passages, reranked), ctx.settings.demo_today)
        if added:
            passages += added
            source_notes.append("added the part of a table that covers the asked value")
        notes["source_notes"] = source_notes
    if not passages:
        return Result(status="not_found", note={"query": query, "why": why_none or "no_usable_source", **notes})
    return Result(passages=passages, note={"query": query, **notes})


async def _verify_not_run(ctx: Context, args: dict) -> Result:  # pragma: no cover - the agent handles verify itself
    raise RuntimeError("verify is run by the agent")


register(Capability(
    name="kb_search", access="public",
    what="Search the bank's documents when the passages you have don't answer a product question.",
    args='{"query": "<short English search words>"}', run=kb_search))

register(Capability(
    name="verify", access="public",
    what="Start the security check (a code on the keypad) before any of the caller's own data or any change to "
         "their cards. Use it when they ask about their own accounts, deposits, loans, cards or transactions, or ask "
         "for a card change, and are not verified yet.",
    args="{}", run=_verify_not_run))
