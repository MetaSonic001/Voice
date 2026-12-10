"""The retriever's query vectors: a repeated query reuses its vector; the GPU wake-up is skipped on a CPU."""

from types import SimpleNamespace

from app.services import retrieval
from app.services.retrieval import Retriever


class CountingEmbedder:
    name, dim = "fake", 3

    def __init__(self):
        self.calls: list[str] = []

    def embed_query(self, text: str) -> list[float]:
        self.calls.append(text)
        return [float(len(text)), 1.0, 0.0]


def _retriever(**settings) -> tuple[Retriever, CountingEmbedder]:
    embedder = CountingEmbedder()
    s = SimpleNamespace(**{"search_provider": "local", "search_runtime": "torch", "device": "cpu", "rerank": False,
                           **settings})
    return Retriever(db=None, embedder=embedder, reranker=None, settings=s), embedder


def test_a_repeated_query_reuses_its_vector():
    r, embedder = _retriever()
    first = r.embed("savings account minimum balance")
    again = r.embed("savings account minimum balance")
    assert again == first and embedder.calls == ["savings account minimum balance"]  # the model ran once
    r.embed("fd rates senior citizen")
    assert len(embedder.calls) == 2  # a different query runs the model


def test_the_cache_keeps_only_the_most_recent_queries(monkeypatch):
    monkeypatch.setattr(retrieval, "EMBED_CACHE", 2)
    r, embedder = _retriever()
    for q in ("a", "b", "a", "c"):  # "a" was used again, so "b" is the oldest when "c" arrives
        r.embed(q)
    r.embed("a")
    r.embed("b")
    assert embedder.calls == ["a", "b", "c", "b"]


def test_no_gpu_wake_up_on_a_cpu():
    r, embedder = _retriever(device="cpu")
    r._last_used = 0  # idle for a long time
    r.warm()
    assert embedder.calls == []  # nothing to wake on a CPU: no extra model run during understanding


def test_a_remote_gpu_is_still_woken():
    r, embedder = _retriever(search_provider="http")
    r._last_used = 0
    r.warm()
    assert embedder.calls == ["warm up"]


async def test_a_stuck_search_vector_does_not_hold_the_turn():
    """Live call 59253c54: keyword search finished, the query vector never came, and the caller heard 52 s of silence.
    Past SEARCH_TIMEOUT_S the turn goes on with the keyword results alone."""
    import time as _time

    class StuckEmbedder(CountingEmbedder):
        def embed_query(self, text):
            _time.sleep(1.0)
            return super().embed_query(text)

    r, _ = _retriever(search_timeout_s=0.2, dense_k=5, keyword_k=5, rerank_candidates=5)
    r.embedder = StuckEmbedder()
    r.keyword = lambda query, k: []
    timings: dict = {}
    started = _time.perf_counter()
    await r.search("fd rates", "fd rates", timings)
    assert _time.perf_counter() - started < 0.8 and timings["dense_timeout"] is True and "keyword_ms" in timings
