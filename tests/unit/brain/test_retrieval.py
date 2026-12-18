"""The retriever: RRF fusion of the two searches; query vectors (a repeated query reuses its vector; the GPU wake-up is
skipped on a CPU)."""

from app.services.retrieval import rrf_fuse
from app.domain import Hit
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


def test_a_call_start_wakes_the_search_model_on_a_cpu_too():
    # office laptop: the first question after idle took 3-4.5 s to embed; the greeting now runs it once
    r, embedder = _retriever(device="cpu")
    r._last_used = 0
    r.warm_for_call()
    r.warm_for_call()  # just used: not again
    assert embedder.calls == ["warm up"]


def test_keep_warm_runs_only_when_idle_and_switched_on():
    r, embedder = _retriever(embed_keep_warm_s=60)
    assert r.keep_warm() is False  # just made: not idle yet
    r._last_used = 0
    assert r.keep_warm() is True and embedder.calls == ["warm up"]
    off, e2 = _retriever(embed_keep_warm_s=0)
    off._last_used = 0
    assert off.keep_warm() is False and e2.calls == []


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


async def test_a_timed_out_search_still_says_how_long_and_where_it_stuck():
    """Live calls 10-11 Dec: the vector step timed out and the call record showed no search time at all (the "missing"
    4.2 s). The timeout, the step it was stuck in and the whole search time are kept."""
    import time as _time

    class StuckEmbedder(CountingEmbedder):
        def embed_query(self, text):
            _time.sleep(0.6)
            return super().embed_query(text)

    r, _ = _retriever(search_timeout_s=0.2, dense_k=5, keyword_k=5, rerank_candidates=5)
    r.embedder = StuckEmbedder()
    r.keyword = lambda query, k: []
    timings: dict = {}
    await r.search("fd rates", "fd rates", timings)
    assert timings["dense_stuck_at"] == "embedding"
    assert 150 <= timings["search_timeout_ms"] < 600 and timings["search_ms"] >= timings["search_timeout_ms"]
    assert "embed_ms" not in timings  # not finished when the turn went on


async def test_a_normal_search_records_each_step():
    r, _ = _retriever(search_timeout_s=3, dense_k=5, keyword_k=5, rerank_candidates=5)
    r.dense = lambda vector, k: []
    r.keyword = lambda query, k: []
    timings: dict = {}
    await r.search("fd rates", "fd rates", timings)
    assert {"embed_ms", "dense_ms", "keyword_ms", "search_ms"} <= timings.keys() and "dense_timeout" not in timings


def test_a_slow_embedding_is_logged_with_why(monkeypatch, caplog):
    import logging
    import time as _time

    class SlowEmbedder(CountingEmbedder):
        def embed_query(self, text):
            _time.sleep(0.05)
            return super().embed_query(text)

    monkeypatch.setattr(retrieval, "SLOW_EMBED_MS", 10)
    r, _ = _retriever()
    r.embedder = SlowEmbedder()
    with caplog.at_level(logging.WARNING, logger="app.services.retrieval"):
        r.embed("savings account minimum balance")
    record = next(x for x in caplog.records if x.getMessage() == "slow query embedding")
    assert record.data["wall_ms"] >= 40 and record.data["cpu_ms"] < record.data["wall_ms"]  # it slept: waiting, not CPU
    assert "process_cpu_ms" in record.data


def test_host_starvation_is_measured_from_linux_counters():
    # steal in clock ticks (100 a second here), pressure stalls in microseconds
    delta = retrieval._host_delta({"steal": 10, "cpu": 1_000, "memory": 0}, {"steal": 30, "cpu": 251_000, "memory": 900_000})
    assert delta["cpu_stall_ms"] == 250 and delta["memory_stall_ms"] == 900 and delta["steal_ms"] > 0
    assert retrieval._host_delta({}, {}) == {}  # not Linux: nothing added


# ───────── RRF fusion (was test_fusion.py) ─────────
def _hit(cid: str) -> Hit:
    return Hit(chunk_id=cid, text="", section_path="", document_id="d", document_title="D", version_id="v", version_no=1)


def test_chunks_found_by_both_searches_rank_first():
    dense = [_hit("a"), _hit("b"), _hit("c")]
    keyword = [_hit("c"), _hit("d")]
    fused = rrf_fuse(dense, keyword)
    assert fused[0].chunk_id == "c"  # rank 3 + rank 1 beats rank 1 alone
    assert fused[0].dense_rank == 3 and fused[0].keyword_rank == 1
    assert {h.chunk_id for h in fused} == {"a", "b", "c", "d"}
