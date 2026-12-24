"""Document lifecycle: upload, versions, replace, update, disable, delete/purge, roll back, re-index.

Processing runs in the background worker, in steps that survive a restart: `prepare` (parse, clean, cut into passages,
take over vectors that exist already), `embed_some` (the passages still without a vector, a few at a time), `finish` (the
switch to the new version, in one transaction, so search never sees a half-indexed document).
"""

import hashlib
import json
import logging
import time
import uuid
from datetime import date
from pathlib import Path

from app.adapters.parsers import SUPPORTED_TYPES, ParserRouter
from app.db import Database
from app.logs import log
from app.ports import Embedder, FileStore
from app.services import kbclean
from app.services.chunking import chunk_blocks, content_hash
from app.services.guard import instruction_like

logger = logging.getLogger(__name__)


class DocumentError(ValueError):
    """A client-side problem (bad file, unknown id, invalid state). Mapped to HTTP 4xx."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def detect_type(filename: str, data: bytes) -> str:
    """The extension picks the parser; the first bytes must agree with it (a renamed binary is rejected). A text file with
    an extension nobody knows is still text."""
    ext = Path(filename).suffix.lower().lstrip(".")
    ext = {"markdown": "md", "text": "txt", "htm": "html", "xhtml": "html", "jsonl": "json", "ndjson": "json", "xlsm": "xlsx"}.get(ext, ext)
    if ext == "passages" or ext not in SUPPORTED_TYPES:
        if ext in KNOWN_BINARY or not _is_text(data):
            raise DocumentError(f"unsupported file type '.{ext}'; supported: "
                                f"{', '.join(sorted(SUPPORTED_TYPES - {'passages'}))}, zip", 415)
        return "txt"
    head = data[:4096]
    if ext == "pdf":
        ok = b"%PDF-" in head[:1024]  # some writers put a few bytes in front
    elif ext in ("docx", "xlsx", "pptx"):
        ok = head.startswith(b"PK\x03\x04")  # Office files are ZIP archives
    else:
        ok = _is_text(data)
    if not ok:
        raise DocumentError(f"file content does not look like .{ext}", 415)
    return ext


KNOWN_BINARY = {"exe", "dll", "png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "doc", "xls", "ppt", "rtf", "rar", "7z",
                "gz", "tar", "mp3", "mp4", "wav", "zip", "npz", "js", "css", "py", "sql", "sh", "bat", "ps1"}


def _is_text(data: bytes) -> bool:
    """UTF-8 (also with the stray NUL characters some PDF fonts leave behind: 21 website files were refused for one of
    those, 23 Dec), UTF-16 with its mark, or the Windows code page without control characters."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return len(data) % 2 == 0
    try:
        text = data.decode("utf-8")
        return sum(c < " " and c not in "\t\n\r\f" for c in text) < 0.4 * max(1, len(text))
    except UnicodeDecodeError:
        return not any(c < 32 and c not in (9, 10, 12, 13) for c in data)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class DocumentService:
    def __init__(self, db: Database, store: FileStore, parser: ParserRouter, embedder: Embedder, settings, vectors=None):
        self.db, self.store, self.parser, self.embedder, self.settings = db, store, parser, embedder, settings
        self.vectors = vectors  # NumpyVectors (VECTOR_STORE=numpy); None = pgvector inside Postgres
        bank_file = getattr(settings, "bank_data_file", None)
        self._customer_workbook_hash = hashlib.sha256(bank_file.read_bytes()).hexdigest() if bank_file and bank_file.is_file() else None

        self._furniture: dict[str, dict] = {}  # website or folder -> the lines its pages repeat

    def check_allowed(self, filename: str, sha: str) -> None:
        """The customer workbook is never indexed, whatever it arrives in."""
        self._check_customer_workbook(filename, sha, "knowledge", None)

    def _check_customer_workbook(self, filename: str, sha: str, purpose: str, options: dict | None) -> None:
        protected = Path(filename).name.lower() == "inbound_voice_agent_dummy_data.xlsx" or sha == self._customer_workbook_hash
        if protected and purpose == "knowledge" and (options or {}).get("sheets") != ["Acct Debit card Mapping"]:
            raise DocumentError("Customer workbook sheets cannot be indexed. Use purpose=data, or select only Acct Debit card Mapping.")

    # ---------- upload ----------

    def upload(self, filename: str, data: bytes, *, title: str | None = None, category: str | None = None,
               purpose: str = "knowledge", effective_from: date | None = None, options: dict | None = None) -> dict:
        if purpose not in ("knowledge", "data"):
            raise DocumentError("purpose must be 'knowledge' or 'data'")
        self._check_size(data)
        file_type = detect_type(filename, data)
        sha = hashlib.sha256(data).hexdigest()
        self._check_customer_workbook(filename, sha, purpose, options)
        with self.db.connection() as conn:
            dup = conn.execute(
                "SELECT d.id FROM document_versions v JOIN documents d ON d.id = v.document_id "
                "WHERE v.sha256 = %s AND d.deleted_at IS NULL AND d.purpose = %s LIMIT 1", (sha, purpose)).fetchone()
            if dup:
                return {**self.get(str(dup["id"])), "deduplicated": True}
            doc_id = str(uuid.uuid4())
            with conn.transaction():
                conn.execute("INSERT INTO documents (id, title, category, purpose) VALUES (%s, %s, %s, %s)",
                             (doc_id, title or Path(filename).stem, category, purpose))
                self._add_version(conn, doc_id, 1, filename, file_type, data, sha, effective_from, options or {})
        log(logger, "document uploaded", document_id=doc_id, file=filename, type=file_type, purpose=purpose)
        return {**self.get(doc_id), "deduplicated": False}

    def add_version(self, doc_id: str, filename: str, data: bytes, effective_from: date | None = None,
                    options: dict | None = None) -> dict:
        doc = self._doc(doc_id)
        self._check_size(data)
        file_type = detect_type(filename, data)
        sha = hashlib.sha256(data).hexdigest()
        self._check_customer_workbook(filename, sha, doc["purpose"], options)
        with self.db.connection() as conn:
            same = conn.execute("SELECT version_no FROM document_versions WHERE document_id = %s AND sha256 = %s "
                                "AND status IN ('queued','processing','indexed')", (doc_id, sha)).fetchone()
            if same:
                return {**self.get(doc_id), "deduplicated": True}
            with conn.transaction():
                n = conn.execute("SELECT coalesce(max(version_no), 0) + 1 AS n FROM document_versions WHERE document_id = %s",
                                 (doc_id,)).fetchone()["n"]
                prev_options = {}
                if doc["current_version_id"]:
                    prev_options = conn.execute("SELECT options FROM document_versions WHERE id = %s",
                                                (doc["current_version_id"],)).fetchone()["options"]
                self._add_version(conn, doc_id, n, filename, file_type, data, sha, effective_from,
                                  options if options is not None else prev_options)
        log(logger, "document version added", document_id=doc_id, version=n)
        return {**self.get(doc_id), "deduplicated": False}

    def _add_version(self, conn, doc_id, n, filename, file_type, data, sha, effective_from, options) -> str:
        version_id = str(uuid.uuid4())
        key = f"{doc_id}/{version_id}/{Path(filename).name}"
        self.store.put(key, data)
        conn.execute(
            "INSERT INTO document_versions (id, document_id, version_no, filename, file_type, size_bytes, sha256, "
            "storage_key, status, effective_from, options) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s,%s)",
            (version_id, doc_id, n, filename, file_type, len(data), sha, key, effective_from, json.dumps(options)))
        conn.execute("INSERT INTO jobs (id, kind, version_id, priority) VALUES (%s, 'ingest', %s, 0)", (str(uuid.uuid4()), version_id))
        return version_id

    @staticmethod
    def find_same(source: str, sha: str, text_sha: str | None, conn) -> str | None:
        """The document that already has exactly this file, or the same text from the same place."""
        row = conn.execute(
            "SELECT d.id FROM document_versions v JOIN documents d ON d.id = v.document_id WHERE d.deleted_at IS NULL "
            "AND d.purpose = 'knowledge' AND (v.sha256 = %s OR (d.source = %s AND v.text_sha = %s)) "
            "AND (v.id = d.current_version_id OR v.status IN ('queued', 'processing', 'ready')) LIMIT 1", (sha, source, text_sha)).fetchone()
        return str(row["id"]) if row else None

    def adopt(self, *, source: str, title: str, tags: dict, filename: str, file_type: str, key: str, size: int, sha: str,
              text_sha: str | None, effective_from: date | None, priority: int, upload_id: str | None = None,
              options: dict | None = None) -> tuple[str, str]:
        """A file of an upload, already stored: a new document, or a new version of the one that came from the same place
        (web address, or path in the folder). ("added" | "updated" | "same", document id)."""
        with self.db.connection() as conn, conn.transaction():
            if same := self.find_same(source, sha, text_sha, conn):
                return "same", same
            old = conn.execute("SELECT id, tags FROM documents WHERE source = %s AND deleted_at IS NULL FOR UPDATE", (source,)).fetchone()
            doc_id, n = (str(old["id"]), 0) if old else (str(uuid.uuid4()), 0)
            if old:
                n = conn.execute("SELECT max(version_no) AS n FROM document_versions WHERE document_id = %s", (doc_id,)).fetchone()["n"] or 0
                if (old["tags"] or {}).get("auto"):  # what a person set on the page stays
                    conn.execute("UPDATE documents SET tags = tags || %s WHERE id = %s", (json.dumps(tags), doc_id))
            else:
                conn.execute("INSERT INTO documents (id, title, purpose, source, tags) VALUES (%s, %s, 'knowledge', %s, %s)",
                             (doc_id, title, source, json.dumps(tags)))
            version_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO document_versions (id, document_id, version_no, filename, file_type, size_bytes, sha256, text_sha, "
                "storage_key, status, effective_from, priority, upload_id, options) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued',%s,%s,%s,%s)",
                (version_id, doc_id, n + 1, filename[:200], file_type, size, sha, text_sha, key, effective_from, priority,
                 upload_id, json.dumps(options or {})))
            conn.execute("INSERT INTO jobs (id, kind, version_id, priority) VALUES (%s, 'ingest', %s, %s)",
                         (str(uuid.uuid4()), version_id, priority))
        return ("updated" if old else "added"), doc_id

    def _check_size(self, data: bytes) -> None:
        if not data:
            raise DocumentError("empty file")
        if len(data) > self.settings.max_upload_mb * 1024 * 1024:
            raise DocumentError(f"file larger than {self.settings.max_upload_mb} MB", 413)

    # ---------- processing (called by the worker) ----------

    def process_version(self, version_id: str) -> dict:
        """All steps for one version, now."""
        self.prepare(version_id)
        while self.embed_some(version_id=version_id):
            pass
        with self.db.connection() as conn:
            return conn.execute("SELECT report FROM document_versions WHERE id = %s", (version_id,)).fetchone()["report"]

    def _version(self, version_id: str) -> dict:
        with self.db.connection() as conn:
            return conn.execute("SELECT v.*, d.title, d.purpose, d.source FROM document_versions v "
                                "JOIN documents d ON d.id = v.document_id WHERE v.id = %s", (version_id,)).fetchone()

    def _parse(self, v: dict) -> tuple[list, kbclean.Cleaned, dict]:
        """(blocks as the file has them, the cleaned ones, the parser's report)"""
        options = {"product_prefixes": [p for p in self.settings.product_title_prefixes.split("|") if p], **(v["options"] or {})}
        with self.store.local_path(v["storage_key"]) as path:
            parsed = self.parser.parse(path, v["file_type"], options)
        if options.get("as_is") or v["file_type"] == "passages":  # a person asked for the text untouched
            return parsed.blocks, kbclean.Cleaned(parsed.blocks), parsed.report
        source = v["source"] or ""
        return parsed.blocks, kbclean.clean(parsed.blocks, self.site_lines(kbclean.site_of(source)), source), parsed.report

    def site_lines(self, site: str) -> dict:
        if site and site not in self._furniture:
            with self.db.connection() as conn:
                self._furniture[site] = {r["line"]: (r["home"], r["files"]) for r in conn.execute(
                    "SELECT line, home, files FROM kb_furniture WHERE site = %s", (site,)).fetchall()}
        return self._furniture.get(site, {})

    def forget_furniture(self) -> None:
        self._furniture.clear()

    def cleaning(self, doc_id: str) -> dict:
        """What cleaning took out of a document's newest version, line by line, worked out again from the stored file."""
        self._doc(doc_id)
        with self.db.connection() as conn:
            row = conn.execute("SELECT id FROM document_versions WHERE document_id = %s ORDER BY version_no DESC LIMIT 1", (doc_id,)).fetchone()
        _, cleaned, _ = self._parse(self._version(str(row["id"])))
        return {**cleaned.report(), "lines": [{"text": t[:400], "why": why} for t, why in cleaned.removed[:500]], "count": len(cleaned.removed)}

    def prepare(self, version_id: str) -> None:
        v = self._version(version_id)
        with self.db.connection() as conn:
            conn.execute("UPDATE document_versions SET status = 'processing', error = NULL WHERE id = %s", (version_id,))
        started = time.perf_counter()
        report: dict = {"file_type": v["file_type"]}
        if v["purpose"] != "knowledge":
            self.finish(version_id, {**report, "stored_only": True})
            return
        _, cleaned, parse_report = self._parse(v)
        report.update(parse_report, cleaning=cleaned.report())
        drafts = chunk_blocks(cleaned.blocks, v["title"], self.settings.chunk_target_words, self.settings.chunk_max_words)
        if not drafts:
            raise DocumentError("no text could be extracted from this file")
        flagged = sum(instruction_like(d.text) for d in drafts)
        if flagged:  # kept out of answers by services/kbmeta.select_sources; shown on the KB page for a person to review
            logger.warning("document text looks like instructions to the assistant", extra={"data": {"count": flagged}})
        report.update(parse_ms=round((time.perf_counter() - started) * 1000), instruction_like_passages=flagged, chunks=len(drafts),
                      table_chunks=sum(d.kind == "table" for d in drafts), avg_words=round(sum(d.word_count for d in drafts) / len(drafts)))
        with self.db.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.execute("DELETE FROM chunks WHERE version_id = %s AND pending", (version_id,))
            cur.executemany(
                "INSERT INTO chunks (id, version_id, ordinal, kind, section_path, text, content_hash, word_count, embed_hash, pending) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,true)",
                [(str(uuid.uuid4()), version_id, i, d.kind, d.section_path, d.text, content_hash(d), d.word_count,
                  _sha(d.embed_text)) for i, d in enumerate(drafts)])
            cur.execute("UPDATE document_versions SET report = %s WHERE id = %s", (json.dumps(report), version_id))
            self._reuse(conn, version_id, v["file_type"] == "passages")
        self._finish_ready(version_id)

    def _reuse(self, conn, version_id: str, ready_made: bool) -> None:
        """The same text never goes through the model twice: its vector is taken from the passage that has it (an older
        version, a copy of the page) or from the ready-made ones (kb_vectors)."""
        kind = "vector" if self.vectors is None else "real[]"
        conn.execute(
            f"INSERT INTO chunk_embeddings (chunk_id, model, embedding) SELECT DISTINCT ON (c.id) c.id, e.model, e.embedding "
            f"FROM chunks c JOIN chunks o ON o.embed_hash = c.embed_hash AND o.id <> c.id "
            f"JOIN chunk_embeddings e ON e.chunk_id = o.id AND e.model = %s WHERE c.version_id = %s AND c.pending "
            f"ON CONFLICT DO NOTHING", (self.embedder.name, version_id))
        key = "encode(sha256(convert_to(c.text, 'UTF8')), 'hex')" if ready_made else "c.embed_hash"
        conn.execute(
            f"INSERT INTO chunk_embeddings (chunk_id, model, embedding) SELECT c.id, k.model, k.embedding::{kind} "
            f"FROM chunks c JOIN kb_vectors k ON k.text_hash = {key} AND k.model = %s WHERE c.version_id = %s AND c.pending "
            f"ON CONFLICT DO NOTHING", (self.embedder.name, version_id))

    def embed_some(self, limit: int = 32, version_id: str | None = None) -> int:
        """Vectors for the next passages without one, the most useful documents first. Returns how many words were done
        (0 = nothing left). A restart loses at most one round."""
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT c.id, c.version_id, c.section_path, c.text, c.embed_hash, c.word_count FROM chunks c "
                "JOIN document_versions v ON v.id = c.version_id JOIN documents d ON d.id = v.document_id "
                "WHERE c.pending AND v.status = 'processing' AND d.deleted_at IS NULL "
                + ("AND v.id = %s " if version_id else "") +
                "AND NOT EXISTS (SELECT 1 FROM chunk_embeddings e WHERE e.chunk_id = c.id AND e.model = %s) "
                "ORDER BY v.priority, v.created_at, v.id, c.ordinal LIMIT %s",
                (*([version_id] if version_id else []), self.embedder.name, limit)).fetchall()
        if not rows:
            return 0
        # Passages of about the same length together: in a mixed batch the short ones are padded to the longest, which is
        # wasted work. Small batches on a CPU: a caller's question waits for at most one of them.
        texts = {r["embed_hash"]: f"{r['section_path']}\n{r['text']}" for r in sorted(rows, key=lambda r: r["word_count"])}
        on_cpu = str(getattr(self.embedder, "device", "")).startswith("cpu")
        t = time.perf_counter()
        try:
            made = dict(zip(texts, self.embedder.embed(list(texts.values()), **({"batch_size": 4} if on_cpu else {})), strict=True))
        except Exception as e:
            self.embedder.embed(["test"])  # fails too = the model is down: everything keeps waiting, and the worker tries again
            if len(rows) > 1:  # one passage is the trouble: one at a time, so that the others are not lost with it
                return sum(self.embed_some(1, v) for v in {str(r["version_id"]) for r in rows})
            self.mark_failed(str(rows[0]["version_id"]), f"embedding failed: {type(e).__name__}: {e}")
            return rows[0]["word_count"]
        took = (time.perf_counter() - t) * 1000 / len(rows)
        kind = "vector" if self.vectors is None else "real[]"
        with self.db.connection() as conn, conn.transaction(), conn.cursor() as cur:
            cur.executemany(f"INSERT INTO chunk_embeddings (chunk_id, model, embedding) SELECT id, %s, %s::{kind} FROM chunks "
                            f"WHERE id = %s ON CONFLICT DO NOTHING",  # (the document may have been deleted meanwhile)
                            [(self.embedder.name, str(made[r["embed_hash"]]) if kind == "vector" else [float(x) for x in made[r["embed_hash"]]],
                              r["id"]) for r in rows])
            for v in {r["version_id"] for r in rows}:
                n = sum(r["version_id"] == v for r in rows)
                cur.execute("UPDATE document_versions SET report = jsonb_set(coalesce(report, '{}'), '{embed_ms}', "
                            "to_jsonb(coalesce((report->>'embed_ms')::int, 0) + %s::int)) WHERE id = %s", (round(took * n), v))
        for v in {str(r["version_id"]) for r in rows}:
            self._finish_ready(v)
        return sum(r["word_count"] for r in rows)

    def _finish_ready(self, version_id: str) -> None:
        with self.db.connection() as conn:
            left = conn.execute(
                "SELECT count(*) AS n FROM chunks c WHERE c.version_id = %s AND c.pending AND NOT EXISTS "
                "(SELECT 1 FROM chunk_embeddings e WHERE e.chunk_id = c.id AND e.model = %s)", (version_id, self.embedder.name)).fetchone()["n"]
        if not left:
            self.finish(version_id)

    def finish(self, version_id: str, report: dict | None = None) -> None:
        """Every passage has its vector: this version becomes the current one, or waits as `ready` when the upload is to be
        reviewed first (`put_live`)."""
        with self.db.connection() as conn, conn.transaction():
            v = conn.execute("SELECT v.document_id, v.report, coalesce(u.review_first, false) AS review_first, d.current_version_id = v.id "
                             "AS current FROM document_versions v JOIN documents d ON d.id = v.document_id "
                             "LEFT JOIN kb_uploads u ON u.id = v.upload_id WHERE v.id = %s", (version_id,)).fetchone()
            report = report if report is not None else v["report"] or {}
            conn.execute("DELETE FROM chunks WHERE version_id = %s AND NOT pending", (version_id,))  # re-index: the old passages
            conn.execute("UPDATE chunks SET pending = false WHERE version_id = %s", (version_id,))
            if self.vectors is not None:  # inside the transaction: if the vector store fails, Postgres rolls back too
                rows = conn.execute("SELECT c.id, e.embedding FROM chunks c JOIN chunk_embeddings e ON e.chunk_id = c.id AND e.model = %s "
                                    "WHERE c.version_id = %s ORDER BY c.ordinal", (self.embedder.name, version_id)).fetchall()
                self.vectors.delete_version(version_id)
                self.vectors.add([str(r["id"]) for r in rows], [r["embedding"] for r in rows], [version_id] * len(rows),
                                 [str(v["document_id"])] * len(rows))
            if v["review_first"] and not v["current"]:
                conn.execute("UPDATE document_versions SET status = 'ready', report = %s, indexed_at = now() WHERE id = %s",
                             (json.dumps(report), version_id))
                return
            doc = conn.execute("SELECT current_version_id FROM documents WHERE id = %s FOR UPDATE", (v["document_id"],)).fetchone()
            if doc["current_version_id"] and str(doc["current_version_id"]) != version_id:
                conn.execute("UPDATE document_versions SET status = 'superseded' WHERE id = %s", (doc["current_version_id"],))
            conn.execute("UPDATE document_versions SET status = 'indexed', report = %s, indexed_at = now() WHERE id = %s",
                         (json.dumps(report), version_id))
            conn.execute("UPDATE documents SET current_version_id = %s, updated_at = now(), "
                         "tags = CASE WHEN %s THEN tags || '{\"instruction_flag\": true}'::jsonb ELSE tags - 'instruction_flag' END "
                         "WHERE id = %s", (version_id, report.get("instruction_like_passages", 0) > 0, v["document_id"]))
            self._refresh_active(conn, str(v["document_id"]))
        log(logger, "version indexed", version_id=version_id, chunks=report.get("chunks", 0))

    def mark_failed(self, version_id: str, error: str) -> None:
        # A failed re-index of the current version keeps it 'indexed' (its old chunks are untouched).
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE document_versions v SET error = %s, status = CASE WHEN d.current_version_id = v.id "
                "THEN 'indexed' ELSE 'failed' END FROM documents d WHERE d.id = v.document_id AND v.id = %s",
                (error[:2000], version_id))
            conn.execute("DELETE FROM chunks WHERE version_id = %s AND pending", (version_id,))

    @classmethod
    def _refresh_active(cls, conn, doc_id: str) -> None:
        cls.refresh_active(conn, [doc_id])

    @staticmethod
    def refresh_active(conn, doc_ids: list[str]) -> None:
        conn.execute(
            "UPDATE chunks c SET active = (c.version_id = d.current_version_id AND d.enabled AND NOT c.pending "
            "AND d.deleted_at IS NULL AND d.purpose = 'knowledge') "
            "FROM document_versions v, documents d WHERE c.version_id = v.id AND v.document_id = d.id AND d.id = ANY(%s::uuid[])",
            (doc_ids,))

    # ---------- reads ----------

    def _doc(self, doc_id: str) -> dict:
        try:
            uuid.UUID(doc_id)
        except ValueError:
            raise DocumentError("document not found", 404) from None
        with self.db.connection() as conn:
            doc = conn.execute("SELECT * FROM documents WHERE id = %s AND deleted_at IS NULL", (doc_id,)).fetchone()
        if not doc:
            raise DocumentError("document not found", 404)
        return doc

    def get(self, doc_id: str) -> dict:
        doc = self._doc(doc_id)
        with self.db.connection() as conn:
            versions = conn.execute(
                "SELECT id, version_no, filename, file_type, size_bytes, sha256, status, error, effective_from, options, "
                "report, created_at, indexed_at, (SELECT count(*) FROM chunks c WHERE c.version_id = v.id AND NOT c.pending) AS chunks "
                "FROM document_versions v WHERE document_id = %s ORDER BY version_no DESC", (doc_id,)).fetchall()
        current = next((v for v in versions if v["id"] == doc["current_version_id"]), None)
        return {**doc, "searchable": bool(current) and doc["enabled"] and doc["purpose"] == "knowledge",
                "current_version": current["version_no"] if current else None, "versions": versions}

    def list_documents(self, include_deleted: bool = False) -> list[dict]:
        with self.db.connection() as conn:
            return conn.execute(
                "SELECT d.id, d.title, d.category, d.purpose, d.enabled, d.deleted_at, d.created_at, d.updated_at, d.tags, "
                "v.version_no AS current_version, v.file_type, v.filename, v.effective_from, v.options, "
                "(SELECT count(*) FROM chunks c WHERE c.version_id = d.current_version_id AND NOT c.pending) AS chunks, "
                "(SELECT status FROM document_versions lv WHERE lv.document_id = d.id ORDER BY version_no DESC LIMIT 1) AS latest_status "
                "FROM documents d LEFT JOIN document_versions v ON v.id = d.current_version_id "
                + ("" if include_deleted else "WHERE d.deleted_at IS NULL ") + "ORDER BY d.created_at").fetchall()

    def chunks(self, doc_id: str, version_no: int | None = None) -> dict:
        doc = self._doc(doc_id)
        with self.db.connection() as conn:
            if version_no is None:
                vid = doc["current_version_id"]
            else:
                row = conn.execute("SELECT id FROM document_versions WHERE document_id = %s AND version_no = %s",
                                   (doc_id, version_no)).fetchone()
                vid = row["id"] if row else None
            if not vid:
                raise DocumentError("version not found or not indexed yet", 404)
            rows = conn.execute("SELECT id, ordinal, kind, section_path, text, word_count, active FROM chunks "
                                "WHERE version_id = %s AND NOT pending ORDER BY ordinal", (vid,)).fetchall()
        return {"document_id": doc_id, "version_id": vid, "count": len(rows), "chunks": rows}

    # ---------- changes ----------

    def update(self, doc_id: str, *, title=None, category=None, enabled=None, effective_from=None, tags=None) -> dict:
        doc = self._doc(doc_id)
        with self.db.connection() as conn, conn.transaction():
            if tags is not None:  # a person's correction of the document's type / authority / dates (merged, "" clears a key)
                merged = {**(doc["tags"] or {}), **tags}
                conn.execute("UPDATE documents SET tags = %s WHERE id = %s",
                             (json.dumps({k: v for k, v in merged.items() if v not in ("", None)}), doc_id))
            conn.execute("UPDATE documents SET title = coalesce(%s, title), category = coalesce(%s, category), "
                         "enabled = coalesce(%s, enabled), updated_at = now() WHERE id = %s", (title, category, enabled, doc_id))
            if effective_from is not None and doc["current_version_id"]:
                conn.execute("UPDATE document_versions SET effective_from = %s WHERE id = %s",
                             (effective_from, doc["current_version_id"]))
            if title is not None:  # titles are part of chunk paths; refresh the path prefix in place
                conn.execute("UPDATE chunks c SET section_path = %s || substr(c.section_path, length(%s) + 1) "
                             "FROM document_versions v WHERE c.version_id = v.id AND v.document_id = %s "
                             "AND left(c.section_path, length(%s)) = %s", (title, doc["title"], doc_id, doc["title"], doc["title"]))
            self._refresh_active(conn, doc_id)
        log(logger, "document updated", document_id=doc_id, title=title, category=category, enabled=enabled)
        return self.get(doc_id)

    def delete(self, doc_id: str, purge: bool = False) -> dict:
        if purge:
            with self.db.connection() as conn:
                row = conn.execute("SELECT id FROM documents WHERE id = %s", (doc_id,)).fetchone()
                if not row:
                    raise DocumentError("document not found", 404)
                keys = [r["storage_key"] for r in conn.execute("SELECT storage_key FROM document_versions WHERE document_id = %s", (doc_id,))]
                conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
            if self.vectors is not None:
                self.vectors.delete_document(doc_id)
            self.store.delete_prefix(doc_id)
            for key in keys:  # files that came in an upload are stored under the upload
                if key.startswith("uploads/"):
                    self.store.delete_prefix(key.rsplit("/", 1)[0])
            log(logger, "document purged", document_id=doc_id)
            return {"id": doc_id, "purged": True}
        self._doc(doc_id)
        with self.db.connection() as conn, conn.transaction():
            conn.execute("UPDATE documents SET deleted_at = now(), updated_at = now() WHERE id = %s", (doc_id,))
            self._refresh_active(conn, doc_id)
        log(logger, "document deleted", document_id=doc_id)
        return {"id": doc_id, "deleted": True, "purged": False}

    def activate(self, doc_id: str, version_no: int) -> dict:
        doc = self._doc(doc_id)
        with self.db.connection() as conn, conn.transaction():
            v = conn.execute("SELECT id, status FROM document_versions WHERE document_id = %s AND version_no = %s",
                             (doc_id, version_no)).fetchone()
            if not v:
                raise DocumentError("version not found", 404)
            if v["status"] not in ("indexed", "superseded", "ready"):
                raise DocumentError(f"version {version_no} is '{v['status']}' and cannot be activated", 409)
            if doc["current_version_id"] and doc["current_version_id"] != v["id"]:
                conn.execute("UPDATE document_versions SET status = 'superseded' WHERE id = %s", (doc["current_version_id"],))
            conn.execute("UPDATE document_versions SET status = 'indexed' WHERE id = %s", (v["id"],))
            conn.execute("UPDATE documents SET current_version_id = %s, updated_at = now() WHERE id = %s", (v["id"], doc_id))
            self._refresh_active(conn, doc_id)
        log(logger, "version activated", document_id=doc_id, version=version_no)
        return self.get(doc_id)

    def reindex(self, doc_id: str | None = None, as_is: bool | None = None) -> dict:
        """Queue re-processing of current versions (one document, or all) - e.g. after changing the chunker or model."""
        with self.db.connection() as conn:
            if doc_id:
                self._doc(doc_id)
                rows = conn.execute("SELECT current_version_id AS vid FROM documents WHERE id = %s AND current_version_id IS NOT NULL",
                                    (doc_id,)).fetchall()
                if as_is is not None:
                    conn.execute("UPDATE document_versions SET options = options || %s WHERE id = ANY(%s)",
                                 (json.dumps({"as_is": as_is}), [r["vid"] for r in rows]))
            else:
                rows = conn.execute("SELECT current_version_id AS vid FROM documents WHERE deleted_at IS NULL "
                                    "AND current_version_id IS NOT NULL").fetchall()
            for r in rows:
                conn.execute("INSERT INTO jobs (id, kind, version_id) VALUES (%s, 'ingest', %s)", (str(uuid.uuid4()), r["vid"]))
        return {"queued": len(rows)}

    def jobs(self, status: str | None = None, limit: int = 50) -> list[dict]:
        with self.db.connection() as conn:
            return conn.execute(
                "SELECT j.*, v.filename, v.version_no FROM jobs j LEFT JOIN document_versions v ON v.id = j.version_id "
                + ("WHERE j.status = %s " if status else "") + "ORDER BY j.created_at DESC LIMIT %s",
                ((status, limit) if status else (limit,))).fetchall()
