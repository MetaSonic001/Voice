"""L1: does the hedged Bedrock request fire, and does the second copy win? (research/office-tests.md)

Asks the running brain 8 product questions in one text session (about 16 Bedrock requests, no customer data), then
reads that session's turns from the database and prints, per turn: the understanding and answer calls' first-token
time, whether a second copy was sent, and which copy won.

Run inside the brain container (it has DATABASE_URL and the brain on 127.0.0.1:8000):
    Get-Content research\\scripts\\hedge_probe.py | docker compose exec -T brain python -

Temporary: delete this file once the plan's Phase 2 has its numbers (research/plan.md, rule 2).
"""

import json
import os
import statistics
import time
import urllib.request

import psycopg
from psycopg.rows import dict_row

BRAIN = "http://127.0.0.1:8000/api/v1"
QUESTIONS = [
    "What is the minimum balance for a savings account?",
    "FD ka interest rate kya hai senior citizen ke liye 2 saal?",
    "What is the annual fee on the AU credit card?",
    "Home loan ke liye kya documents chahiye?",
    "What are the interest rates for a recurring deposit?",
    "Gold loan ka interest rate kitna hai?",
    "Is there a charge for a debit card on the savings account?",
    "Tell me about the health insurance you offer.",
]


def post(path: str, body: dict, token: str | None = None) -> dict:
    headers = {"content-type": "application/json"}
    if token:
        headers["x-session-token"] = token
    req = urllib.request.Request(BRAIN + path, json.dumps(body).encode(), headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def ms(v) -> str:
    return f"{v:>6}" if isinstance(v, (int, float)) else "     -"


def main() -> None:
    s = post("/sessions", {"language": "en"})
    sid, token = s["id"], s.get("session_token")
    print(f"session {sid}  ({time.strftime('%Y-%m-%d %H:%M')})\n")
    for i, q in enumerate(QUESTIONS, 1):
        t0 = time.perf_counter()
        try:
            r = post("/ask", {"question": q, "session_id": sid}, token)
            print(f"Q{i} {r.get('outcome'):10} {round((time.perf_counter() - t0) * 1000):>6} ms  {q[:55]}")
        except Exception as e:  # keep going: one failure is a result too
            print(f"Q{i} FAILED {type(e).__name__}: {e}  {q[:55]}")
        time.sleep(2)

    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        rows = conn.execute("SELECT question, total_ms, data FROM traces WHERE session_id = %s ORDER BY created_at",
                            (sid,)).fetchall()

    print("\nturn | total_ms | understand: ttft hedged winner | answer: ttft hedged winner | prompt tokens (u/a)")
    ttft = {"understand": [], "answer": []}
    hedged = {"understand": 0, "answer": 0}
    second_won = 0
    for n, row in enumerate(rows, 1):
        d = row["data"] or {}
        cells = []
        for name in ("understand", "answer"):
            m = d.get(f"{name}_llm") or {}
            if isinstance(m.get("ttft_ms"), (int, float)):
                ttft[name].append(m["ttft_ms"])
            if m.get("hedged"):
                hedged[name] += 1
                second_won += 1 if m.get("hedge_winner") == 1 else 0
            cells.append(f"{ms(m.get('ttft_ms'))} {str(bool(m.get('hedged'))):>6} {str(m.get('hedge_winner')):>6}")
        u, a = d.get("understand_llm") or {}, d.get("answer_llm") or {}
        print(f"{n:>4} | {ms(row['total_ms'])}   | {cells[0]}   | {cells[1]}   | "
              f"{u.get('prompt_tokens', '-')}/{a.get('prompt_tokens', '-')}")

    print("\nSUMMARY")
    for name in ("understand", "answer"):
        v = ttft[name]
        if v:
            print(f"  {name:10} first token: median {statistics.median(v):.0f} ms, max {max(v)} ms, "
                  f"n={len(v)}, hedged {hedged[name]}")
        else:
            print(f"  {name:10} no first-token times recorded")
    print(f"  second copy won: {second_won} of {hedged['understand'] + hedged['answer']} hedges")
    print(f"  hedge setting: LLM_HEDGE_AFTER_MS={os.environ.get('LLM_HEDGE_AFTER_MS', '(default 1800)')}")


if __name__ == "__main__":
    main()
