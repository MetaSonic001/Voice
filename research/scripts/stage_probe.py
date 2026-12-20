"""Where did the time go? Reads turns already stored in the database: no new requests, free.

L1 (19 Dec) showed turns of 6-8 s with only ~1.5-2.5 s inside Bedrock. This prints every stage time recorded for each
turn of a session, so the missing seconds can be named (search embedding, search timeout, PII model, bank, second look).

    Get-Content research\\scripts\\stage_probe.py | docker compose exec -T brain python - 04659ada-d739-4052-aeda-e915389059ea

With no session id it reads the latest session. Temporary: delete once Phase 2 has its numbers (research/plan.md).
"""

import os
import sys

import psycopg
from psycopg.rows import dict_row

SKIP = {"total_ms"}

with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
    sid = sys.argv[1] if len(sys.argv) > 1 else conn.execute(
        "SELECT session_id FROM traces WHERE session_id IS NOT NULL ORDER BY created_at DESC LIMIT 1").fetchone()["session_id"]
    rows = conn.execute("SELECT question, outcome, total_ms, data FROM traces WHERE session_id = %s ORDER BY created_at",
                        (sid,)).fetchall()

print(f"session {sid}: {len(rows)} turns\n")
for n, r in enumerate(rows, 1):
    d = r["data"] or {}
    t = d.get("timings") or {}
    stages = {k: v for k, v in t.items() if isinstance(v, (int, float)) and k not in SKIP}
    flags = {k: v for k, v in t.items() if not isinstance(v, (int, float))}
    u, a = d.get("understand_llm") or {}, d.get("answer_llm") or {}
    print(f"T{n} {r['outcome']:9} total {r['total_ms']} ms  | {str(r['question'])[:60]}")
    print("    stages: " + ", ".join(f"{k}={v}" for k, v in sorted(stages.items(), key=lambda kv: -kv[1])))
    if flags:
        print(f"    flags:  {flags}")
    print(f"    LLM: understand ttft={u.get('ttft_ms')} ms total={u.get('ms') or u.get('latency_ms')} cached={u.get('cache_read_tokens')} | "
          f"answer ttft={a.get('ttft_ms')} ms cached={a.get('cache_read_tokens')}")
    print(f"    reason: {d.get('reason')}  grounding: {(d.get('grounding') or {}).get('level')}\n")
