"""Hybrid retrieval: dense (pgvector, or numpy per VECTOR_STORE) + keyword (Postgres full-text) -> Reciprocal Rank Fusion -> rerank.

Dense search handles meaning and other languages (Hindi/Hinglish questions over English documents);
keyword search handles exact terms and product names. RRF merges both lists by rank;
the cross-encoder reranker then orders the best candidates precisely.
"""

import asyncio
import logging
import os
import threading
import time
from collections import OrderedDict

from app.db import Database
from app.domain import Hit
from app.ports import Embedder, Reranker
from app.services.kbclean import weight_of
from app.services.kbmeta import hit_type

RRF_K = 20
DEEP = 3  # each search looks this many times deeper than it keeps, so that a kind of document with a low weight (articles,
# ended offers: content/knowledge.json) makes room for the ones behind it instead of filling the list
KEYWORD_WEIGHT = 0.5  # a keyword rank counts half a meaning rank: Hindi and Hinglish questions share few words with
# English documents. Measured 23 Dec with the website in the knowledge base, no reranker, against 60 / 1.0: golden
# questions hit@1 50.6 -> 58.2%, hit@6 92.4 -> 93.7%; website questions hit@6 86.5 -> 89.2%.

_HIT_COLUMNS = (
    "c.id AS chunk_id, c.text, c.section_path, d.id AS document_id, d.title AS document_title, "
    "v.id AS version_id, v.version_no, v.effective_from, d.category AS doc_category, d.tags AS doc_tags"
)
_JOIN = "FROM chunks c JOIN document_versions v ON v.id = c.version_id JOIN documents d ON d.id = v.document_id"


def rrf_fuse(dense: list[Hit], keyword: list[Hit]) -> list[Hit]:
    """Merge ranked lists by rank. A chunk found by both gets both contributions, times the weight of its document."""
    merged: dict[str, Hit] = {}
    for hits, field, weight in ((dense, "dense_rank", 1.0), (keyword, "keyword_rank", KEYWORD_WEIGHT)):
        for rank, hit in enumerate(hits, start=1):
            existing = merged.setdefault(hit.chunk_id, hit)
            if existing is not hit:  # keep scores from both searches on one object
                existing.keyword_rank, existing.keyword_score = hit.keyword_rank, hit.keyword_score
            setattr(existing, field, rank)
            existing.rrf += weight * _weight(hit) / (RRF_K + rank)
    return sorted(merged.values(), key=lambda h: h.rrf, reverse=True)


def _weight(hit: Hit) -> float:
    return weight_of(hit_type(hit), hit.doc_tags)


logger = logging.getLogger(__name__)
SLOW_EMBED_MS = 300  # a query embedding slower than this is logged with why (bge-m3 on 4 CPU threads: ~100 ms)


def _major_faults() -> int | None:
    """The process's major page faults so far (Linux; None elsewhere): each one is a page read from disk. The whole
    process, not this thread: the model's own worker threads do most of the reading (13 Dec: counting only this
    thread showed 0 while ONNX Runtime was re-reading its weights file)."""
    try:
        import resource

        return resource.getrusage(resource.RUSAGE_SELF).ru_majflt
    except (ImportError, AttributeError, OSError):
        return None


def _host_counters() -> dict:
    """Linux only (the container), {} elsewhere: CPU time the hypervisor took away from this machine ("steal", in
    clock ticks) and the time tasks stalled waiting for CPU or memory (pressure stall information, microseconds).
    Read around a slow embedding, they tell a busy or memory-starved host (a laptop's Docker VM that Windows trimmed)
    from a slow model: inside the VM both look the same, CPU time equal to wall time (office calls, Dec 2026)."""
    out: dict = {}
    try:
        with open("/proc/stat") as f:
            fields = f.readline().split()
        out["steal"] = int(fields[8]) if len(fields) > 8 else 0
    except (OSError, ValueError, IndexError):
        return {}
    for kind in ("cpu", "memory"):
        try:
            with open(f"/proc/pressure/{kind}") as f:
                out[kind] = int(f.readline().rsplit("total=", 1)[1])  # "some ... total=<us>"
        except (OSError, ValueError, IndexError):
            pass
    return out


def _host_delta(before: dict, after: dict) -> dict:
    tick_ms = 1000 / (os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100)
    delta = {}
    if "steal" in before and "steal" in after:
        delta["steal_ms"] = round((after["steal"] - before["steal"]) * tick_ms)  # all CPUs together
    for kind in ("cpu", "memory"):
        if kind in before and kind in after:
            delta[f"{kind}_stall_ms"] = round((after[kind] - before[kind]) / 1000)
    return delta


EMBED_CACHE = 512  # recent query vectors kept (about 4 KB each): banking questions repeat, the same words give the same vector


class Retriever:
    def __init__(self, db: Database, embedder: Embedder, reranker: Reranker, settings, vectors=None):
        self.db, self.embedder, self.reranker, self.s = db, embedder, reranker, settings
        self.vectors = vectors  # NumpyVectors (VECTOR_STORE=numpy); None = pgvector inside Postgres
        self._last_used = time.monotonic()
        self.last_question = float("-inf")  # the latest search for a caller (the ingest worker steps aside for calls)
        self._vectors_seen: OrderedDict[str, list[float]] = OrderedDict()
        self._seen_lock = threading.Lock()
        self._gpu: bool | None = None

    def embed(self, text: str) -> list[float]:
        """The query's vector. The model is deterministic, so a query asked before (the early search
        and the agent's own search often ask the same words) reuses its vector instead of running the model again."""
        self.last_question = time.monotonic()
        with self._seen_lock:
            if (vector := self._vectors_seen.get(text)) is not None:
                self._vectors_seen.move_to_end(text)
                return vector
        self._last_used = time.monotonic()
        wall, cpu, proc, faults, host = (time.perf_counter(), time.thread_time(), time.process_time(), _major_faults(),
                                         _host_counters())
        vector = self.embedder.embed_query(text)
        wall_ms = _ms(wall)
        if wall_ms >= SLOW_EMBED_MS:
            # Why it was slow: cpu_ms near wall_ms = this thread was on a CPU the whole time - computing, or spinning
            # while it waited for the model's other threads (PyTorch / ONNX Runtime threads spin); cpu_ms far below
            # wall_ms = it waited (the embedder's lock, other work). process_cpu_ms = every thread of the process.
            # disk_reads = model weights read from disk again (Linux major page faults). steal_ms / cpu_stall_ms /
            # memory_stall_ms (Linux): the host took the CPU away, or tasks waited for CPU or memory - a starved
            # machine, not a slow model (18 Dec: 1,450 ms with cpu_ms 1,435 and 7 disk reads on the office laptop).
            after = _major_faults()
            logger.warning("slow query embedding", extra={"data": {
                "wall_ms": wall_ms, "cpu_ms": round((time.thread_time() - cpu) * 1000),
                "process_cpu_ms": round((time.process_time() - proc) * 1000), "words": len(text.split()),
                "disk_reads": after - faults if after is not None and faults is not None else None,
                **_host_delta(host, _host_counters())}})
        with self._seen_lock:
            self._vectors_seen[text] = vector
            if len(self._vectors_seen) > EMBED_CACHE:
                self._vectors_seen.popitem(last=False)
        return vector

    def warm(self) -> None:
        """A GPU that has been idle for ~10 s clocks down and its next run takes ~1 s instead of ~50 ms. Run while
        the question is being understood (an LLM call of ~1 s), this moves that wake-up off the caller's wait.
        On a CPU there is nothing to wake: the extra run would only take CPU from other calls, so it is skipped."""
        if self._gpu is None:
            from app.config import _gpu_search

            self._gpu = _gpu_search(self.s)
        if not self._gpu or time.monotonic() - self._last_used < 8:
            return
        self._last_used = time.monotonic()
        self.embedder.embed_query("warm up")
        if self.s.rerank:
            self.reranker.score("warm up", ["warm up"])

    def warm_for_call(self) -> None:
        """A call is starting (its greeting is playing): run the search model once, so the first question does not pay
        for waking it. Office laptop, Dec 2026: after a few idle minutes the first embedding took 3.0-4.5 s (timed out
        at SEARCH_TIMEOUT_S and the question was refused); the next ones 0.1-0.4 s. cpu_ms was close to wall_ms with no
        disk reads, so the model's memory had gone cold (likely the Docker VM giving memory back to Windows)."""
        self.last_question = time.monotonic()
        if time.monotonic() - self._last_used < 20:
            return
        self._last_used = time.monotonic()
        t = time.perf_counter()
        self.embedder.embed_query("warm up")
        if _ms(t) >= SLOW_EMBED_MS:
            logger.info("search model was cold at call start", extra={"data": {"warm_ms": _ms(t)}})

    def keep_warm(self) -> bool:
        """EMBED_KEEP_WARM_S: run one tiny embedding when the model has been idle that long, so the first question of the
        next call finds it warm. About 0.1 s of CPU each time, only while idle. Returns True if it ran."""
        idle = getattr(self.s, "embed_keep_warm_s", 0)
        if not idle or time.monotonic() - self._last_used < idle:
            return False
        self._last_used = time.monotonic()
        self.embedder.embed_query("warm up")
        return True

    def dense(self, vector: list[float], k: int) -> list[Hit]:
        if self.vectors is not None:
            return self._dense_store(vector, k)
        dim = self.embedder.dim
        with self.db.connection() as conn:
            rows = conn.execute(
                f"SELECT {_HIT_COLUMNS}, 1 - (e.embedding::vector({dim}) <=> %s::vector({dim})) AS score "
                f"{_JOIN} JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.model = %s "
                f"WHERE c.active ORDER BY e.embedding::vector({dim}) <=> %s::vector({dim}) LIMIT %s",
                (str(vector), self.embedder.name, str(vector), k)).fetchall()
        return [Hit(**_hit(r), dense_score=float(r["score"])) for r in rows]

    def _dense_store(self, vector: list[float], k: int) -> list[Hit]:
        """The numpy vector store finds the nearest chunks among the searchable document versions; Postgres supplies their text.
        `c.active` is checked again, so a document turned off a moment ago never comes back."""
        with self.db.connection() as conn:
            versions = [str(r["v"]) for r in conn.execute(
                "SELECT current_version_id AS v FROM documents WHERE enabled AND deleted_at IS NULL "
                "AND purpose = 'knowledge' AND current_version_id IS NOT NULL").fetchall()]
            found = self.vectors.search([float(x) for x in vector], k, versions)
            if not found:
                return []
            rows = {str(r["chunk_id"]): r for r in conn.execute(
                f"SELECT {_HIT_COLUMNS} {_JOIN} WHERE c.active AND c.id = ANY(%s::uuid[])",
                ([cid for cid, _ in found],)).fetchall()}
        return [Hit(**_hit(rows[cid]), dense_score=score) for cid, score in found if cid in rows]

    def keyword(self, query: str, k: int) -> list[Hit]:
        if not query.strip():
            return []
        with self.db.connection() as conn:
            # Any matching word counts, and a rare word counts for more (inverse document frequency): in the whole
            # website "bank" and "account" are in most passages, "locker" in a few. Each word is one index lookup, then
            # only the best 200 passages are read to break ties by how close together the words are. Measured 23 Dec on
            # 4,465 passages: 117 -> 28 ms (p95 272 -> 68) against counting the matching words per passage, same accuracy.
            rows = conn.execute(
                f"WITH q AS MATERIALIZED (SELECT quote_literal(lex)::tsquery AS word "
                f"FROM unnest(tsvector_to_array(to_tsvector('english', %s))) AS lex), "
                f"found AS MATERIALIZED (SELECT c.id, q.word FROM q JOIN chunks c ON c.tsv @@ q.word WHERE c.active), "
                f"freq AS (SELECT word::text AS w, count(*) AS n FROM found GROUP BY 1), "
                f"total AS (SELECT count(*)::float AS n FROM chunks WHERE active), "
                f"best AS (SELECT f.id, sum(ln(1 + total.n / freq.n)) AS weight FROM found f "
                f"JOIN freq ON freq.w = f.word::text, total GROUP BY f.id ORDER BY weight DESC, f.id LIMIT 200), "
                f"phrase AS (SELECT string_agg(word::text, ' | ')::tsquery AS words FROM q) "
                f"SELECT {_HIT_COLUMNS}, best.weight + ts_rank_cd(c.tsv, phrase.words, 1) AS score "
                f"FROM best JOIN chunks c ON c.id = best.id JOIN document_versions v ON v.id = c.version_id "
                f"JOIN documents d ON d.id = v.document_id, phrase ORDER BY score DESC, c.id LIMIT %s",
                (query, k)).fetchall()
        return [Hit(**_hit(r), keyword_score=float(r["score"])) for r in rows]

    def rerank(self, query: str, hits: list[Hit]) -> list[Hit]:
        scores = self.reranker.score(query, [f"{h.section_path}\n{h.text}" for h in hits])
        for hit, score in zip(hits, scores):
            hit.rerank_score = score
        return sorted(hits, key=lambda h: h.rerank_score or 0.0, reverse=True)

    async def search(self, dense_query: str, keyword_query: str, timings: dict,
                     dense_vector: list[float] | None = None) -> tuple[list[Hit], list[Hit]]:
        """Returns (reranked candidates, fused list before reranking). Dense and keyword run in parallel."""

        began = time.perf_counter()
        progress: dict = {}  # what the vector side has done so far (read when it runs past SEARCH_TIMEOUT_S)

        async def dense_task():
            t = time.perf_counter()
            if dense_vector is None:
                progress["step"] = "embedding"
                vector = await asyncio.to_thread(self.embed, dense_query)
                timings["embed_ms"] = _ms(t)
            else:
                vector = dense_vector
            t2 = time.perf_counter()
            progress["step"] = "vector search"
            hits = await asyncio.to_thread(self.dense, vector, self.s.dense_k * DEEP)
            timings["dense_ms"] = _ms(t2)
            progress["step"] = "done"
            return hits

        async def keyword_task():
            t = time.perf_counter()
            hits = await asyncio.to_thread(self.keyword, keyword_query, self.s.keyword_k * DEEP)
            timings["keyword_ms"] = _ms(t)
            return hits

        async def dense_in_time():
            # A stuck search-vector step must not hold the caller in silence (live call 59253c54: keyword search was
            # done in 0.3 s, the query vector never came, 52 s of silence until the caller spoke). Past SEARCH_TIMEOUT_S
            # the turn goes on with the keyword results alone, and says so (reason search_timeout, not low_relevance).
            limit = getattr(self.s, "search_timeout_s", 0) or None
            task = asyncio.ensure_future(dense_task())
            try:
                return await asyncio.wait_for(asyncio.shield(task), limit)
            except TimeoutError:
                timings["dense_timeout"] = True
                timings["search_timeout_ms"] = _ms(began)
                timings["dense_stuck_at"] = progress.get("step", "embedding")
                logger.warning("search vector timed out; keyword results only",
                               extra={"data": {"limit_s": limit, "stuck_at": timings["dense_stuck_at"]}})
                # The worker thread cannot be stopped; when it does finish, log how long it really took (the measure
                # of how slow the model was), so a slow embedding is visible even when it was not waited for.
                task.add_done_callback(lambda done: logger.warning(
                    "search vector finished late", extra={"data": {"total_ms": _ms(began), "stuck_at":
                                                                   timings.get("dense_stuck_at")}})
                    if not done.cancelled() and done.exception() is None else None)
                return []

        dense_hits, keyword_hits = await asyncio.gather(dense_in_time(), keyword_task())
        fused = rrf_fuse(dense_hits, keyword_hits)
        candidates = fused[: self.s.rerank_candidates]
        if not self.s.rerank:  # RERANK=false: keep the RRF order; no rerank_ms (the step did not run)
            timings["search_ms"] = _ms(began)
            return without_reranker(candidates), fused
        t = time.perf_counter()
        reranked = await asyncio.to_thread(self.rerank, keyword_query or dense_query, candidates) if candidates else []
        timings["rerank_ms"] = _ms(t)
        timings["search_ms"] = _ms(began)  # the whole step as the caller waited for it (parallel parts counted once)
        return reranked, fused


def without_reranker(candidates: list[Hit]) -> list[Hit]:
    """RERANK=false. The candidates in the RRF order, each with `rerank_score` = its RRF score scaled to 0..1 (1.0 =
    first in both searches), so the code after search (passage trim, source checks) works unchanged. This score only
    orders passages: it does not say whether they answer the question, so the refusal gate uses the embedding
    similarity instead (`Conversation`, MIN_DENSE_SCORE)."""
    best = (1 + KEYWORD_WEIGHT) / (RRF_K + 1)
    for h in candidates:
        h.rerank_score = round(min(1.0, h.rrf / best), 4)
    return candidates


def _hit(row: dict) -> dict:
    return {
        "chunk_id": str(row["chunk_id"]),
        "text": row["text"],
        "section_path": row["section_path"],
        "document_id": str(row["document_id"]),
        "document_title": row["document_title"],
        "version_id": str(row["version_id"]),
        "version_no": row["version_no"],
        "effective_from": row["effective_from"].isoformat() if row["effective_from"] else None,
        "doc_category": row["doc_category"],
        "doc_tags": row["doc_tags"] or {},
    }


def _ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)
