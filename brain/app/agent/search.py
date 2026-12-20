"""The early search (D19): started the moment the caller's words arrive, beside the PII check, so its time hides
behind work that happens anyway instead of being added after the LLM (S1, 20 Dec: search ran last, ~3 s in series).

The gate is cheap code: search only for words that could be a product question. The model can still ask for a search
with its own words (`kb_search`); if those are the same words, this search's result is reused.

The caller's own words go only to our local search model and our own database: nothing leaves the brain. Traces and
logs record the masked words, never these.
"""

import asyncio
import re

from app.services.confirm import read_reply

MIN_WORDS = 3
_DIGITS_ONLY = re.compile(r"^[\d\s]+$")


def worth_searching(text: str) -> bool:
    """False for a plain yes / no, a keypad entry or a few words of small talk; True for anything that could ask
    about a product. Kept generous: a wasted search costs ~0.1 s of CPU, a missing one costs a whole LLM round trip."""
    words = text.split()
    if len(words) < MIN_WORDS or _DIGITS_ONLY.match(text):
        return False
    return read_reply(text) not in ("yes", "no")


_OWN_DATA = re.compile(r"\b(my|mera|meri|mere|apna|apne)\b.{0,30}\b(balance|transactions?|statement|passbook|"
                       r"debits?|credits?)\b|मेरा .{0,20}(बैलेंस|बैलन्स)|मेरे .{0,20}(ट्रांज़ैक्शन|लेन-देन)", re.I)


def about_own_data(text: str) -> bool:
    """The caller asks about their own balance or transactions: the answer comes from the bank, never a passage, so
    the turn doesn't wait for the early search (it is still used if it is already done)."""
    return bool(_OWN_DATA.search(text))


class EarlySearch:
    def __init__(self, retriever, text: str, timings: dict):
        self.text = text
        self.started = asyncio.get_running_loop().time()
        self._task = asyncio.create_task(retriever.search(text, text, timings))

    def covers(self, query: str) -> bool:
        """The model's search words are this search's words (it rarely rewrites a clear question)."""
        return _norm(query) == _norm(self.text)

    def done(self) -> bool:
        return self._task.done()

    async def wait(self, seconds: float) -> list | None:
        """The ranked hits if ready within `seconds`, else None (the search keeps running)."""
        try:
            reranked, _ = await asyncio.wait_for(asyncio.shield(self._task), seconds)
            return reranked
        except TimeoutError:
            return None
        except Exception:  # noqa: BLE001 - a failed early search: the turn goes on without passages
            return None

    async def result(self) -> list:
        reranked, _ = await self._task
        return reranked

    def cancel(self) -> None:
        self._task.cancel()


def _norm(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower()))
