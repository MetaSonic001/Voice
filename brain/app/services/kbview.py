"""What the KB page shows: progress and time left, the documents (paged: there can be thousands), an upload's files with
their questions, and what to review afterwards. Reads only, apart from `bulk`."""



from app.db import Database
from app.services import kbclean
from app.services.documents import DocumentError, DocumentService

# documents of a state; every document is in exactly one
_STATE = ("CASE WHEN lv.status IN ('queued', 'processing') THEN 'pending' WHEN lv.status = 'ready' THEN 'ready' "
          "WHEN lv.status = 'failed' AND d.current_version_id IS NULL THEN 'failed' WHEN d.purpose = 'data' THEN 'stored' "
          "WHEN NOT d.enabled THEN 'off' ELSE 'live' END")
_ROWS = (f"SELECT d.id, d.title, d.category, d.purpose, d.enabled, d.source, d.tags, d.updated_at, {_STATE} AS state, "
         "cv.version_no AS current_version, coalesce(cv.filename, lv.filename) AS filename, cv.effective_from, cv.options, lv.status AS latest_status, "
         "lv.error, lv.id AS latest_id, d.current_version_id, lv.upload_id, lv.report, coalesce(d.tags->>'doc_type', '') AS kind "
         "FROM documents d LEFT JOIN document_versions cv ON cv.id = d.current_version_id "
         "LEFT JOIN LATERAL (SELECT * FROM document_versions x WHERE x.document_id = d.id ORDER BY version_no DESC LIMIT 1) lv ON true "
         "WHERE d.deleted_at IS NULL")
# what a person should look at after an upload: (code, condition on the newest version, words for the page)
REVIEW = [
    ("failed", "lv.status = 'failed'", "Could not be read"),
    ("instructions", "coalesce((lv.report->>'instruction_like_passages')::int, 0) > 0",
     "Has text that reads like orders to the assistant (those passages are never used)"),
    ("cleaned", "coalesce((lv.report->'cleaning'->>'words_removed')::float, 0) > "
                "0.5 * (coalesce((lv.report->'cleaning'->>'words')::float, 0) + coalesce((lv.report->'cleaning'->>'words_removed')::float, 0)) "
                "AND coalesce((lv.report->'cleaning'->>'words_removed')::int, 0) > 40", "More than half of its words were repeats"),
    ("torn", "coalesce((lv.report->'cleaning'->>'unreadable')::float, 0) > 0.1", "Part of its text can't be read"),
    ("short", "coalesce((lv.report->'cleaning'->>'words')::int, 100) < 20", "Almost no text"),
]


class KbView:
    def __init__(self, db: Database, documents: DocumentService, worker, uploads, settings):
        self.db, self.documents, self.worker, self.uploads, self.s = db, documents, worker, uploads, settings

    def kinds(self) -> list[dict]:
        return [{"id": k["id"], "name": k["name"], "weight": k["weight"]} for k in kbclean.config()["kinds"]]

    def status(self) -> dict:
        w, model = self.worker, self.documents.embedder.name
        with self.db.connection() as conn:
            p = conn.execute(
                "SELECT (SELECT count(*) FROM chunks WHERE active) AS live, (SELECT count(*) FROM chunks WHERE pending) AS in_work, "
                "count(*) AS waiting, coalesce(sum(c.word_count), 0) AS words FROM chunks c WHERE c.pending AND NOT EXISTS "
                "(SELECT 1 FROM chunk_embeddings e WHERE e.chunk_id = c.id AND e.model = %s)", (model,)).fetchone()
            docs = {r["state"]: r["n"] for r in conn.execute(f"SELECT state, count(*) AS n FROM ({_ROWS}) q GROUP BY 1", ()).fetchall()}
            queued = conn.execute("SELECT count(*) AS n, coalesce(sum((f.plan->>'words_to_embed')::int), 0) AS words, "
                                  "coalesce(sum((f.plan->>'to_embed')::int), 0) AS passages FROM jobs j "
                                  "JOIN document_versions v ON v.id = j.version_id LEFT JOIN kb_upload_files f ON f.storage_key = v.storage_key "
                                  "WHERE j.status IN ('queued', 'running')").fetchone()
            now = conn.execute("SELECT d.title FROM document_versions v JOIN documents d ON d.id = v.document_id WHERE v.status = 'processing' "
                               "ORDER BY v.priority, v.created_at, v.id LIMIT 1").fetchone()
            uploads = conn.execute("SELECT u.id, u.name, u.status, u.error, u.review_first, u.created_at, count(v.id) AS total, "
                                   "count(v.id) FILTER (WHERE v.status NOT IN ('queued', 'processing')) AS finished FROM kb_uploads u "
                                   "LEFT JOIN document_versions v ON v.upload_id = u.id WHERE u.status <> 'discarded' "
                                   "GROUP BY u.id ORDER BY u.created_at DESC LIMIT 5").fetchall()
        waiting, words = p["waiting"] + queued["passages"], int(p["words"]) + int(queued["words"])
        speed = w.words_per_s or None
        return {"documents": docs, "passages": {"live": p["live"], "waiting": waiting, "ready_in_work": p["in_work"] - p["waiting"]},
                "words_waiting": words, "words_per_s": round(speed, 1) if speed else None,
                "seconds_left": round(words / speed) if speed and words else None, "now": now["title"] if now and waiting else None,
                "paused": w.paused, "trouble": w.trouble, "waiting_for_call": bool(words) and w.waiting_for_call(), "step": self.uploads.step,
                "on": "GPU" if not w.on_cpu else "CPU", "uploads": uploads}

    def documents_page(self, q: str = "", kind: str = "", state: str = "", upload: str = "", offset: int = 0, limit: int = 50) -> dict:
        where, args = "true", []
        for word in q.lower().split()[:8]:
            where += " AND lower(title || ' ' || coalesce(source, '') || ' ' || coalesce(filename, '') || ' ' || coalesce(category, '')) LIKE %s"
            args.append("%" + word.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%")
        for value, column in ((kind, "kind"), (state, "state"), (upload, "upload_id::text")):
            if value:
                where, args = f"{where} AND {column} = %s", [*args, value]
        with self.db.connection() as conn:
            rows = conn.execute(f"SELECT q.*, count(*) OVER () AS total FROM ({_ROWS}) q WHERE {where} ORDER BY updated_at DESC, title LIMIT %s OFFSET %s",
                                (*args, min(max(limit, 1), 200), max(offset, 0))).fetchall()
            counts = {str(r["v"]): r["n"] for r in conn.execute(
                "SELECT version_id AS v, count(*) AS n FROM chunks WHERE version_id = ANY(%s) GROUP BY 1",
                ([r["current_version_id"] or r["latest_id"] for r in rows],)).fetchall()}
            by_kind = conn.execute(f"SELECT kind, count(*) AS n, count(*) FILTER (WHERE enabled) AS enabled FROM ({_ROWS}) q GROUP BY 1").fetchall()
        for r in rows:
            r["chunks"] = counts.get(str(r["current_version_id"] or r["latest_id"]), 0)
            r.pop("report")
        return {"total": rows[0]["total"] if rows else 0, "documents": rows, "kinds": by_kind}

    def upload(self, upload_id: str) -> dict:
        """An upload's check: totals, groups to choose from, questions and suggestions; after the start, what became of it."""
        with self.db.connection() as conn:
            up = conn.execute("SELECT * FROM kb_uploads WHERE id::text = %s", (upload_id,)).fetchone()
            if not up:
                raise DocumentError("upload not found", 404)
            statuses = {r["status"]: r["n"] for r in conn.execute(
                "SELECT status, count(*) AS n FROM kb_upload_files WHERE upload_id = %s GROUP BY 1", (upload_id,)).fetchall()}
            groups = conn.execute(
                "SELECT plan->>'kind' AS kind, plan->>'folder' AS folder, count(*) AS files, "
                "count(*) FILTER (WHERE decision = 'leave') AS left_out, sum((plan->>'passages')::int) AS passages, "
                "sum((plan->>'to_embed')::int) AS to_embed, sum((plan->>'words_to_embed')::int) AS words, "
                "coalesce(sum((plan->>'words_to_embed')::int) FILTER (WHERE decision IS DISTINCT FROM 'leave'), 0) AS words_chosen, "
                "coalesce(sum((plan->>'to_embed')::int) FILTER (WHERE decision IS DISTINCT FROM 'leave'), 0) AS to_embed_chosen "
                "FROM kb_upload_files WHERE upload_id = %s AND status = 'ready' GROUP BY 1, 2 ORDER BY 3 DESC", (upload_id,)).fetchall()
            questions = conn.execute("SELECT id, path, plan, decision FROM kb_upload_files WHERE upload_id = %s AND status = 'ready' "
                                     "AND plan ? 'question' ORDER BY path LIMIT 300", (upload_id,)).fetchall()
            ideas = conn.execute("SELECT plan->'suggestion'->>'code' AS code, count(*) AS files, min(plan->'suggestion'->>'why') AS example, "
                                 "count(*) FILTER (WHERE decision = 'leave') AS left_out, sum((plan->>'words_to_embed')::int) AS words "
                                 "FROM kb_upload_files WHERE upload_id = %s AND status = 'ready' AND plan ? 'suggestion' GROUP BY 1", (upload_id,)).fetchall()
            replaces = conn.execute("SELECT count(*) AS n FROM kb_upload_files WHERE upload_id = %s AND status = 'ready' AND plan ? 'replaces' "
                                    "AND decision IS DISTINCT FROM 'leave'", (upload_id,)).fetchone()["n"]
        return {**up, "statuses": statuses, "groups": groups, "questions": questions, "suggestions": ideas, "new_versions": replaces,
                "words_per_s": self._speed()}

    def _speed(self) -> float:
        """Measured, or a careful first guess (this laptop: 1.07 s a passage on a CPU, 30 a second on a small GPU)."""
        return round(self.worker.words_per_s or (110 if self.worker.on_cpu else 4000), 1)

    def upload_files(self, upload_id: str, *, status: str = "", kind: str = "", folder: str | None = None, suggestion: str = "", q: str = "",
                     offset: int = 0, limit: int = 50) -> dict:
        where, args = "upload_id::text = %s", [upload_id]
        for value, sql in ((status, "status = %s"), (kind, "plan->>'kind' = %s"), (suggestion, "plan->'suggestion'->>'code' = %s")):
            if value:
                where, args = f"{where} AND {sql}", [*args, value]
        if folder is not None:
            where, args = where + " AND plan->>'folder' = %s", [*args, folder]
        for word in q.lower().split()[:8]:
            where += " AND lower(path || ' ' || coalesce(plan->>'title', '')) LIKE %s"
            args.append("%" + word.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%")
        with self.db.connection() as conn:
            rows = conn.execute(f"SELECT id, path, size_bytes, status, reason, plan, decision, as_is, document_id, count(*) OVER () AS total "
                                f"FROM kb_upload_files WHERE {where} ORDER BY path LIMIT %s OFFSET %s",
                                (*args, min(max(limit, 1), 200), max(offset, 0))).fetchall()
        return {"total": rows[0]["total"] if rows else 0, "files": rows}

    def review(self, upload_id: str) -> dict:
        out = []
        with self.db.connection() as conn:
            for code, condition, words in REVIEW:
                rows = conn.execute(f"SELECT d.id, d.title, lv.error, count(*) OVER () AS total FROM documents d JOIN LATERAL "
                                    f"(SELECT * FROM document_versions x WHERE x.document_id = d.id ORDER BY version_no DESC LIMIT 1) lv ON true "
                                    f"WHERE d.deleted_at IS NULL AND lv.upload_id::text = %s AND lv.status NOT IN ('queued', 'processing') AND {condition} "
                                    f"ORDER BY d.title LIMIT 50", (upload_id,)).fetchall()
                if rows:
                    out.append({"code": code, "why": words, "total": rows[0]["total"], "documents": rows})
            n = {r["status"]: r["n"] for r in conn.execute("SELECT v.status, count(*) AS n FROM document_versions v JOIN documents d "
                 "ON d.id = v.document_id WHERE d.deleted_at IS NULL AND v.upload_id::text = %s GROUP BY 1", (upload_id,)).fetchall()}
        return {"findings": out, "versions": n}

    def bulk(self, action: str, *, ids: list[str] | None = None, kind: str = "", state: str = "") -> int:
        """Switch many documents on or off, or try failed ones again."""
        if action not in ("enable", "disable", "retry") or not (ids or kind or state):
            raise DocumentError("choose documents, a kind or a state, and enable, disable or retry")
        where, args = "purpose = 'knowledge'", []
        for value, sql in ((ids, "id = ANY(%s::uuid[])"), (kind, "kind = %s"), (state, "state = %s")):
            if value:
                where, args = f"{where} AND {sql}", [*args, value]
        with self.db.connection() as conn, conn.transaction():
            rows = conn.execute(f"SELECT id, latest_id, latest_status FROM ({_ROWS}) q WHERE {where}", args).fetchall()
            if action == "retry":
                rows = [r for r in rows if r["latest_status"] == "failed"]
                for r in rows:
                    conn.execute("UPDATE document_versions SET status = 'queued', error = NULL WHERE id = %s", (r["latest_id"],))
                    conn.execute("INSERT INTO jobs (id, kind, version_id, priority) VALUES (gen_random_uuid(), 'ingest', %s, 0)", (r["latest_id"],))
            else:
                doc_ids = [str(r["id"]) for r in rows]
                conn.execute("UPDATE documents SET enabled = %s, updated_at = now() WHERE id = ANY(%s::uuid[])", (action == "enable", doc_ids))
                self.documents.refresh_active(conn, doc_ids)
        return len(rows)
