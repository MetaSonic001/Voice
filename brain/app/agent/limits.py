"""Limits on one LLM call: the caller is on the line, so a model that never stops must be stopped (office D15, 24 Dec: one
reply repeated the same header line for 375 s). The length limit is sent to the model (AGENT_MAX_OUTPUT_TOKENS), the time
limit is kept here (AGENT_LLM_MAX_S), and the header reader stops a model that repeats itself (protocol.MAX_LINES).
"""

import asyncio
from collections.abc import AsyncIterator


async def within(stream: AsyncIterator[str], seconds: float) -> AsyncIterator[str]:
    """The stream's pieces, for at most `seconds` in all; then TimeoutError. 0 = no limit."""
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds if seconds > 0 else None
    pieces = aiter(stream)
    while True:
        try:
            piece = await asyncio.wait_for(anext(pieces), None if end is None else max(0.0, end - loop.time()))
        except StopAsyncIteration:
            return
        yield piece


def estimate_usage(meta: dict, messages: list[dict], written: str) -> None:
    """Token counts come with the end of a reply; a stopped one has none. Estimated from the text, so its cost is not
    shown as zero (thinking is not in it: a floor)."""
    if meta.get("completion_tokens"):
        return
    meta.update(completion_tokens=max(1, len(written.encode()) // 4),
                prompt_tokens=meta.get("prompt_tokens") or round(sum(len(m["content"]) for m in messages) / 4.4),
                usage_estimated=True)
