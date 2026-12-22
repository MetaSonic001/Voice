"""Sessions and traces (one trace per question)."""

import json
import hashlib
import hmac
import re
import secrets
import uuid

from app.db import Database
from app.services.audit import now_utc, turn_hash


_AMOUNT = re.compile(r"₹\s?[\d,]+(?:\.\d+)?")


class TraceStore:
    def __init__(self, db: Database):
        self.db = db

    def create_session(self, language: str | None = None, caller_number: str | None = None) -> dict:
        """`caller_number`: the number the call came from (telephony caller ID; picked in the test UI)."""
        session_id = str(uuid.uuid4())
        access_token = secrets.token_urlsafe(32)
        with self.db.connection() as conn:
            row = conn.execute("INSERT INTO sessions (id, language, caller_number, access_hash) VALUES (%s, %s, %s, %s) "
                               "RETURNING id, language, created_at", (session_id, language, caller_number,
                               hashlib.sha256(access_token.encode()).hexdigest())).fetchone()
        return dict(row) | {"session_token": access_token}

    def owns_session(self, session_id: str, token: str) -> bool:
        if not _is_uuid(session_id) or not token or len(token) > 128:
            return False
        with self.db.connection() as conn:
            row = conn.execute("SELECT access_hash, ended_at FROM sessions WHERE id = %s", (session_id,)).fetchone()
        return bool(row and not row["ended_at"] and row["access_hash"] and
                    hmac.compare_digest(row["access_hash"], hashlib.sha256(token.encode()).hexdigest()))

    def session_exists(self, session_id: str) -> bool:
        if not _is_uuid(session_id):
            return False
        with self.db.connection() as conn:
            return conn.execute("SELECT 1 FROM sessions WHERE id = %s", (session_id,)).fetchone() is not None

    def history(self, session_id: str, turns: int) -> list[dict]:
        """The last turns, for resolving follow-ups. Answers that disclosed account data are replaced by a
        placeholder: balances and transactions never go back to the LLM."""
        with self.db.connection() as conn:
            rows = conn.execute("SELECT question, answer, language, intent, outcome, data FROM traces WHERE session_id = %s "
                                "AND outcome NOT IN ('error', 'interrupted') ORDER BY created_at DESC LIMIT %s",
                                (session_id, turns)).fetchall()
        for r in rows:
            data = r.pop("data", None) or {}
            if data.get("said_masked"):  # Vaani only (prompt.turn_text): its own words with slots, never the values
                r["shown"] = data["said_masked"]
            if data.get("contains_customer_data") or data.get("personal") or data.get("journey"):
                r["answer"] = "(customer information was handled by the verified banking workflow)"
            elif (data.get("vaani") or {}).get("slots_used") or (r["intent"] == "personal" and r["outcome"] == "answered"):
                # slots_used: Vaani said the caller's values, whatever the outcome (an answer that ends in a question is
                # "clarify": until 23 Dec its balance went back to the LLM with the next turn)
                r["answer"] = "(account details were given)"
            elif r["intent"] in ("action", "issue", "fraud", "confirmation"):
                # keep what was being done (card ending 6712, a complaint) for "that card" / "it"; hide the money
                r["answer"] = _AMOUNT.sub("₹(amount)", r["answer"])
        return list(reversed(rows))

    def cut_off(self, session_id: str) -> list[str]:
        """Masked questions the caller talked over since the last turn that was answered: they got no reply, so `history`
        leaves them out (call aba09872: "what is the FD rate for two years" was lost this way)."""
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT question FROM traces WHERE session_id = %s AND outcome = 'interrupted' AND created_at > COALESCE("
                "(SELECT max(created_at) FROM traces WHERE session_id = %s AND outcome NOT IN ('interrupted', 'error')), "
                "'-infinity') ORDER BY created_at DESC LIMIT 2", (session_id, session_id)).fetchall()
        return [r["question"][:300] for r in reversed(rows) if r["question"]]

    def facts(self, session_id: str) -> dict:
        with self.db.connection() as conn:
            row = conn.execute("SELECT facts FROM sessions WHERE id = %s", (session_id,)).fetchone()
        return dict(row["facts"] or {}) if row else {}

    def save_facts(self, session_id: str, facts: dict) -> None:
        with self.db.connection() as conn:
            conn.execute("UPDATE sessions SET facts = %s WHERE id = %s", (json.dumps(facts), session_id))

    def pending(self, session_id: str) -> dict | None:
        """The question the agent is waiting on in this call ("Shall I block card ending 6712?"), if any."""
        with self.db.connection() as conn:
            row = conn.execute("SELECT pending FROM sessions WHERE id = %s", (session_id,)).fetchone()
        return row["pending"] if row else None

    def set_pending(self, session_id: str, pending: dict | None) -> None:
        with self.db.connection() as conn:
            conn.execute("UPDATE sessions SET pending = %s WHERE id = %s",
                         (json.dumps(pending, default=str) if pending else None, session_id))

    def last_answer(self, session_id: str) -> str | None:
        """What the agent last said in this call, in full (for "can you repeat that")."""
        with self.db.connection() as conn:
            row = conn.execute("SELECT answer FROM traces WHERE session_id = %s AND answer <> '' AND outcome NOT IN "
                               "('error', 'interrupted') ORDER BY created_at DESC LIMIT 1", (session_id,)).fetchone()
        return row["answer"] if row else None

    def last_answer_record(self, session_id: str) -> dict | None:
        with self.db.connection() as conn:
            return conn.execute("SELECT question, answer, intent, data FROM traces WHERE session_id = %s "
                                "AND answer <> '' AND outcome NOT IN ('error', 'interrupted') "
                                "ORDER BY created_at DESC LIMIT 1", (session_id,)).fetchone()

    def has_event(self, session_id: str, kind: str) -> bool:
        with self.db.connection() as conn:
            return conn.execute("SELECT 1 FROM call_events WHERE session_id = %s AND kind = %s LIMIT 1",
                                (session_id, kind)).fetchone() is not None

    def last_language(self, session_id: str) -> str | None:
        with self.db.connection() as conn:
            row = conn.execute("SELECT language FROM traces WHERE session_id = %s ORDER BY created_at DESC LIMIT 1",
                               (session_id,)).fetchone()
        return row["language"] if row else None

    def session(self, session_id: str) -> dict | None:
        if not _is_uuid(session_id):
            return None
        with self.db.connection() as conn:
            s = conn.execute("SELECT id, language, created_at, customer_id, verified_at, facts FROM sessions WHERE id = %s",
                             (session_id,)).fetchone()
            if not s:
                return None
            s["turns"] = conn.execute(
                "SELECT id AS trace_id, created_at, question, language, intent, outcome, answer, total_ms "
                "FROM traces WHERE session_id = %s ORDER BY created_at", (session_id,)).fetchall()
        return s

    def save(self, trace: dict) -> str:
        """Save one turn, chained to the previous turn of the session (see services/audit.py). Returns its hash."""
        sid = trace.get("session_id")
        with self.db.connection() as conn, conn.transaction():
            prev = ""
            if sid:  # the row lock orders concurrent saves of one session, so the chain has no forks
                row = conn.execute("SELECT chain_hash FROM sessions WHERE id = %s FOR UPDATE", (sid,)).fetchone()
                prev = (row or {}).get("chain_hash") or ""
            created = now_utc()
            digest = turn_hash(prev, trace, created)
            conn.execute(
                "INSERT INTO traces (id, session_id, created_at, question, language, intent, outcome, answer, total_ms, "
                "data, prev_hash, hash) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (trace["id"], sid, created, trace["question"], trace.get("language"), trace.get("intent"),
                 trace["outcome"], trace["answer"], trace["total_ms"], json.dumps(trace["data"], default=str),
                 prev, digest))
            if sid:
                conn.execute("UPDATE sessions SET chain_hash = %s, chain_len = chain_len + 1 WHERE id = %s", (digest, sid))
        return digest

    def add_voice_timings(self, trace_id: str, timings: dict) -> None:
        with self.db.connection() as conn:
            conn.execute("UPDATE traces SET data = jsonb_set(data, '{voice}', %s::jsonb) WHERE id = %s",
                         (json.dumps(timings), trace_id))

    def add_feedback(self, trace_id: str, verdict: str, note: str) -> bool:
        """A tester's judgement of one answer, kept with its trace (and counted in /v1/stats)."""
        with self.db.connection() as conn:
            row = conn.execute("UPDATE traces SET data = jsonb_set(data, '{feedback}', %s::jsonb) WHERE id = %s RETURNING id",
                               (json.dumps({"verdict": verdict, "note": note}), trace_id)).fetchone()
        return row is not None

    def get(self, trace_id: str) -> dict | None:
        if not _is_uuid(trace_id):
            return None
        with self.db.connection() as conn:
            return conn.execute("SELECT * FROM traces WHERE id = %s", (trace_id,)).fetchone()

    def recent(self, limit: int = 50, outcome: str | None = None) -> list[dict]:
        with self.db.connection() as conn:
            return conn.execute(
                "SELECT id, session_id, created_at, question, language, intent, outcome, answer, total_ms FROM traces "
                + ("WHERE outcome = %s " if outcome else "") + "ORDER BY created_at DESC LIMIT %s",
                ((outcome, limit) if outcome else (limit,))).fetchall()

    def stats(self, hours: int = 24) -> dict:
        with self.db.connection() as conn:
            outcomes = conn.execute("SELECT outcome, count(*) AS n FROM traces WHERE created_at > now() - make_interval(hours => %s) "
                                    "GROUP BY outcome", (hours,)).fetchall()
            feedback = conn.execute("SELECT data->'feedback'->>'verdict' AS verdict, count(*) AS n FROM traces "
                                    "WHERE data ? 'feedback' AND created_at > now() - make_interval(hours => %s) "
                                    "GROUP BY 1", (hours,)).fetchall()
            latency = conn.execute(
                "SELECT count(*) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY total_ms) AS p50, "
                "percentile_cont(0.95) WITHIN GROUP (ORDER BY total_ms) AS p95 FROM traces "
                "WHERE created_at > now() - make_interval(hours => %s)", (hours,)).fetchone()
            docs = conn.execute(
                "SELECT count(*) FILTER (WHERE deleted_at IS NULL) AS documents, "
                "(SELECT count(*) FROM chunks WHERE active) AS searchable_chunks, "
                "(SELECT count(*) FROM jobs WHERE status IN ('queued','running')) AS pending_jobs FROM documents").fetchone()
            stages = conn.execute(
                "SELECT stage, count(v) AS n, percentile_cont(0.5) WITHIN GROUP (ORDER BY v) AS p50, "
                "percentile_cont(0.95) WITHIN GROUP (ORDER BY v) AS p95, percentile_cont(0.99) WITHIN GROUP (ORDER BY v) AS p99 "
                # first audio of the reply (the opener, when one was said); before 22 Nov first_audio_ms also counted the timed filler
                "FROM (SELECT s.stage, (CASE WHEN s.stage IN ('first_audio_ms', 'voice_to_voice_ms') THEN t.data->'voice'->>s.stage "
                "ELSE t.data->'timings'->>s.stage END)::numeric AS v FROM traces t, "
                "(VALUES ('first_audio_ms'), ('voice_to_voice_ms'), ('understand_ms'), ('bank_ms'), ('embed_ms'), ('rerank_ms'), ('llm_ttft_ms'), ('total_ms')) AS s(stage) "
                "WHERE t.created_at > now() - make_interval(hours => %s)) x WHERE v IS NOT NULL GROUP BY stage", (hours,)).fetchall()
            degraded = conn.execute(
                "SELECT count(*) FILTER (WHERE coalesce((data->'answer_llm'->>'retries')::int, 0) + "
                "coalesce((data->'understand_llm'->>'retries')::int, 0) > 0) AS rate_limit_retries, "
                "count(*) FILTER (WHERE data->'answer_llm' ? 'fallback_for' OR data->'understand_llm' ? 'fallback_for') AS fallback_used, "
                "count(*) FILTER (WHERE data->'understand_llm'->>'schema_repair' = 'local') AS router_repaired_in_code, "
                "count(*) FILTER (WHERE data->'understand_llm'->>'schema_repair' = 'retry') AS router_retried "
                "FROM traces WHERE created_at > now() - make_interval(hours => %s)", (hours,)).fetchone()
        return {"window_hours": hours, "questions": latency["n"], "latency_ms": {"p50": latency["p50"], "p95": latency["p95"]},
                "stages_ms": {r["stage"]: {"n": r["n"], "p50": r["p50"], "p95": r["p95"], "p99": r["p99"]} for r in stages},
                "llm_retries_and_fallbacks": degraded,
                "outcomes": {r["outcome"]: r["n"] for r in outcomes},
                "feedback": {r["verdict"]: r["n"] for r in feedback}, **docs}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False
