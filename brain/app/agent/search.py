"""The early search (D19): started the moment the caller's words arrive, beside the PII check, so its time hides
behind work that happens anyway instead of being added after the LLM (S1, 20 Dec: search ran last, ~3 s in series).

The gate is cheap code: search only for words that could be a product question. The model can still ask for a search
with its own words (`kb_search`); if those are the same words, this search's result is reused.

The caller's own words go only to our local search model and our own database: nothing leaves the brain. Traces and
logs record the masked words, never these.
"""

import asyncio
import re

from app.services.confirm import plain_no, read_reply

MIN_WORDS = 3
_DIGITS_ONLY = re.compile(r"^[\d\s]+$")


def worth_searching(text: str) -> bool:
    """False for a plain yes / no, a keypad entry or a few words of small talk; True for anything that could ask
    about a product. Kept generous: a wasted search costs ~0.1 s of CPU, a missing one costs a whole LLM round trip."""
    words = text.split()
    if len(words) < MIN_WORDS or _DIGITS_ONLY.match(text):
        return False
    # Only a reply with nothing else in it: "batao" and "बताइए" are also "tell me", so "home loan ke baare mein bataiye"
    # was taken for a yes, never searched, and cost a second LLM call (call 3fb137b3, 3.5 s)
    return not (read_reply(text, strict=True) == "yes" or plain_no(text))


_OWN_DATA = re.compile(r"\b(my|mera|meri|mere|apna|apne)\b.{0,30}\b(balance|transactions?|statement|passbook|"
                       r"debits?|credits?)\b|मेरा .{0,20}(बैलेंस|बैलन्स)|मेरे .{0,20}(ट्रांज़ैक्शन|लेन-देन)", re.I)


def about_own_data(text: str) -> bool:
    """The caller asks about their own balance or transactions: the answer comes from the bank, never a passage, so
    the turn doesn't wait for the early search (it is still used if it is already done)."""
    return bool(_OWN_DATA.search(text))


class EarlySearch:
    """One search of the caller's words, started before the turn needs it: during the end-of-turn wait (the voice
    engine's `prepare`, while Smart Turn decides the caller has finished) or, failing that, as the turn starts, beside
    the PII check. Its timings are its own and are copied into every turn that adopts it."""

    def __init__(self, retriever, text: str, timings: dict | None = None):
        self.text = text
        self.started = asyncio.get_running_loop().time()
        self.timings: dict = {}
        self._sinks: list[dict] = [timings] if timings is not None else []
        self._task = asyncio.create_task(retriever.search(text, text, self.timings))
        self._task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            task.exception()  # retrieved: a failed early search is not an error (the turn goes on without passages)
        self._flush()

    def _flush(self) -> None:
        for sink in self._sinks:
            sink.update(self.timings)

    def adopt(self, timings: dict) -> None:
        """A turn takes over this search (started during the end-of-turn wait): its timings go to that turn too."""
        self._sinks.append(timings)
        timings["search_head_start_ms"] = round((asyncio.get_running_loop().time() - self.started) * 1000)
        if self._task.done():
            self._flush()

    def covers(self, query: str) -> bool:
        """The model's search words are this search's words (it rarely rewrites a clear question)."""
        return _norm(query) == _norm(self.text)

    def done(self) -> bool:
        return self._task.done()

    async def wait(self, seconds: float) -> list | None:
        """The ranked hits if ready within `seconds`, else None (the search keeps running)."""
        try:
            reranked, _ = await asyncio.wait_for(asyncio.shield(self._task), seconds)
            self._flush()
            return reranked
        except TimeoutError:
            return None
        except Exception:  # noqa: BLE001 - a failed early search: the turn goes on without passages
            return None

    async def result(self) -> list:
        reranked, _ = await self._task
        self._flush()
        return reranked

    def cancel(self) -> None:
        self._task.cancel()


def _norm(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))
