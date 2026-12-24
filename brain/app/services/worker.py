"""Background ingestion worker: one thread. First the jobs table (check an upload, add its files, prepare a version;
FOR UPDATE SKIP LOCKED, so several processes can share a database), then vectors for the passages that wait for one,
a few at a time. Everything it does is in the database, so a restart goes on where it stopped.

Embedding steps aside for callers: on a CPU it stops while a call is asking questions, and a person can pause it."""

import logging
import threading
import time
import traceback
from collections.abc import Callable

from app.db import Database
from app.logs import log
from app.services.documents import DocumentService

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 2
CALL_QUIET_S = 60  # a call counts as going on until this long after its last question


class IngestWorker:
    def __init__(self, db: Database, documents: DocumentService, poll_s: float = 1.0, uploads=None,
                 last_question: Callable[[], float] | None = None):
        self.db, self.documents, self.poll_s, self.uploads = db, documents, poll_s, uploads
        self.last_question = last_question or (lambda: float("-inf"))  # time.monotonic() of the latest search for a caller
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ingest-worker", daemon=True)
        self.busy = False
        self.paused = False
        self.trouble = ""  # the last error of the embedding model; it is tried again until it works
        self.words_per_s: float | None = None  # measured while embedding; the time left is worked out from it
        self.on_cpu = str(getattr(documents.embedder, "device", "")).startswith("cpu")

    def start(self) -> None:
        with self.db.connection() as conn:  # jobs left 'running' by a crash go back to the queue
            conn.execute("UPDATE jobs SET status = 'queued' WHERE status = 'running'")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    def run_pending(self) -> int:
        """Process everything now (used by tests and CLI). Returns how many jobs ran."""
        count = 0
        while self._take_one() or self._embed():
            count += 1
        return count

    def waiting_for_call(self) -> bool:
        return self.on_cpu and time.monotonic() - self.last_question() < CALL_QUIET_S

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self._take_one():
                    continue
                if self.paused or self.waiting_for_call() or not self._embed():
                    self._stop.wait(self.poll_s)
            except Exception as e:  # never let the worker die
                logger.exception("worker loop error")
                self.trouble = type(e).__name__
                self._stop.wait(max(self.poll_s, 10))

    def _embed(self) -> bool:
        t = time.perf_counter()
        self.busy = True
        try:
            words = self.documents.embed_some(limit=8 if self.on_cpu else 64)
        finally:
            self.busy = False
        self.trouble = ""
        if words:
            speed = words / max(1e-3, time.perf_counter() - t)
            self.words_per_s = speed if self.words_per_s is None else 0.9 * self.words_per_s + 0.1 * speed
        return bool(words)

    def _take_one(self) -> bool:
        with self.db.connection() as conn, conn.transaction():
            job = conn.execute(
                "SELECT id, kind, version_id, upload_id, attempts FROM jobs WHERE status = 'queued' "
                "ORDER BY priority, created_at FOR UPDATE SKIP LOCKED LIMIT 1").fetchone()
            if not job:
                return False
            conn.execute("UPDATE jobs SET status = 'running', attempts = attempts + 1, started_at = now() WHERE id = %s",
                         (job["id"],))
        self.busy = True
        started = time.perf_counter()
        try:
            if job["kind"] == "check":
                self.uploads.check(str(job["upload_id"]))
            elif job["kind"] == "add":
                self.uploads.add(str(job["upload_id"]))
            else:
                self.documents.prepare(str(job["version_id"]))
            status, error = "done", None
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            logger.error("ingest failed", extra={"data": {"job_id": str(job["id"]), "error": error,
                                                          "trace": traceback.format_exc(limit=5)}})
            retry = job["attempts"] + 1 < MAX_ATTEMPTS and not isinstance(e, ValueError)
            status = "queued" if retry else "failed"
            if not retry and job["version_id"]:
                self.documents.mark_failed(str(job["version_id"]), str(e) if isinstance(e, ValueError) else error)
        finally:
            self.busy = False
        with self.db.connection() as conn:
            conn.execute("UPDATE jobs SET status = %s, error = %s, finished_at = now() WHERE id = %s",
                         (status, error, job["id"]))
        log(logger, "job finished", job_id=str(job["id"]), status=status,
            ms=round((time.perf_counter() - started) * 1000))
        return True

    def pending(self) -> int:
        with self.db.connection() as conn:
            return conn.execute("SELECT (SELECT count(*) FROM jobs WHERE status IN ('queued', 'running')) + "
                                "(SELECT count(*) FROM document_versions WHERE status = 'processing') AS n").fetchone()["n"]
