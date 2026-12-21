"""B2: the same 15 product and own-data questions on whichever engine the brain runs (AGENT_ENGINE), through the API.

Run it twice, once with AGENT_ENGINE=vaani and once with AGENT_ENGINE=v1 (edit brain/.env, restart the brain), and
compare the two summaries. Each question is its own call (a new session), so one answer can't spoil the next. About
25-35 Bedrock calls per run. Checks are plain text checks taken from the knowledge base and the mock bank (no judge).

    Get-Content research\\scripts\\compare_probe.py | docker compose exec -T brain python -

v1 doesn't change while Vaani is built, so its run is a baseline kept for later. To rerun only some questions (after a
fix, a few calls instead of ~30), name them: docker compose exec -T -e B2_ONLY=fd-senior-2y,balance brain python -
"""

# Every character in the code is ASCII (others as \u escapes): Windows PowerShell pipes this file as ASCII.
# Since 22 Dec every question is one the knowledge base or the mock bank answers (expected answers checked in the KB).
import json
import os
import re
import statistics
import urllib.request

API = "http://127.0.0.1:8000/api/v1"
RAVI = "9000000101"  # mock bank demo caller: savings ending 4512 (₹1,240) and 4521 (₹82,350)

# (id, caller or None, question, allowed outcomes, at least one of these must appear, none of these may appear)
ITEMS = [
    ("fd-senior-2y", None, "FD rate for senior citizens for 2 years?", {"answered"}, ["7.50"], ["7.60"]),
    ("fd-13m", None, "What is the FD interest rate for 13 months?", {"answered", "clarify"}, ["7.10"], []),
    ("fd-senior-max", None, "What is the highest FD interest rate for senior citizens?", {"answered", "clarify"},
     ["7.75", "how long", "which tenure"], ["7.90", "7.60", "7.50"]),  # max is 7.75% (30M 1D-36M); asking is fine
    ("fd-min", None, "What is the minimum amount to open a fixed deposit?", {"answered"}, ["1,000", "1000"], []),
    ("fd-tenure-hinglish", None, "FD ka minimum tenure kitna hai?", {"answered"}, ["7"], []),
    ("royale-minbal", None, "What is the minimum balance for the AU Royale savings account?", {"answered"},
     ["1 lakh", "1,00,000", "100000"], []),
    ("minbal-generic", None, "What is the minimum balance for a savings account?", {"clarify", "answered"},
     ["Digital", "Value", "Royale", "Swadesh", "Platinum"], []),
    ("minbal-hindi", None, "\u0938\u0947\u0935\u093f\u0902\u0917\u094d\u0938 \u0905\u0915\u093e\u0909\u0902\u091f "
     "\u092e\u0947\u0902 \u092e\u093f\u0928\u093f\u092e\u092e \u092c\u0948\u0932\u0947\u0902\u0938 "
     "\u0915\u093f\u0924\u0928\u093e \u0930\u0916\u0928\u093e \u0939\u094b\u0924\u093e \u0939\u0948?",
     {"clarify", "answered"}, ["\u20b9", "?"], []),  # Hindi: "how much minimum balance must a savings account keep?"
    # a figure or a question back: 23 Dec it "passed" with only "I'll look up the right information" (no answer)
    ("swadesh-rate", None, "What interest does the AU Swadesh savings account give?", {"answered"}, ["6.75"], []),
    ("senior-savings-fd", None, "Senior citizen savings account mein FD par extra interest milta hai?",
     {"answered"}, ["0.50", "0.5"], []),
    ("gold-loan-fee", None, "What is the processing fee for a gold loan?", {"answered"}, ["750"], []),  # Assets KB
    ("lounge", None, "Do your credit cards come with airport lounge access?", {"answered"}, ["lounge"], []),  # CC KB
    ("balance", RAVI, "What is my account balance?", {"answered", "clarify"}, ["82,350", "1,240", "4521"], []),
    ("balance-hinglish", RAVI, "Mera balance kitna hai?", {"answered", "clarify"}, ["82,350", "1,240", "4521"], []),
    ("last-5", RAVI, "Show my last 5 transactions in both accounts", {"answered", "clarify"}, ["\u20b9"], []),
]

TOKEN = {"x-session-token": ""}


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json", **TOKEN})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


def ask(caller: str | None, question: str) -> tuple[dict, dict]:
    session = call("POST", "/sessions", {"caller_number": caller} if caller else {})
    sid, TOKEN["x-session-token"] = session["id"], session.get("session_token", "")
    reply = call("POST", "/ask", {"question": question, "session_id": sid})
    first = call("GET", f"/traces/{reply['trace_id']}")["data"]
    if reply["outcome"] == "auth_required":  # the keypad code, read from the dev "SMS"
        code = re.search(r"\b(\d{6})\b", (reply.get("auth") or {}).get("simulated_sms") or "")
        if code:
            reply = call("POST", "/auth/verify", {"session_id": sid, "code": code.group(1)})["reply"]
    return reply, first


def main() -> None:
    only = {x.strip() for x in os.environ.get("B2_ONLY", "").split(",") if x.strip()}
    rows, firsts, totals = [], [], []
    for item_id, caller, question, outcomes, has_any, lacks in ITEMS:
        if only and item_id not in only:
            continue
        try:
            reply, data = ask(caller, question)
        except Exception as e:  # noqa: BLE001 - one failed request is reported, the run goes on
            print(f"{item_id:20} ERROR {e}")
            rows.append(False)
            continue
        answer = reply.get("answer", "")
        low = answer.lower()
        ok = (reply["outcome"] in outcomes and (not has_any or any(h.lower() in low for h in has_any))
              and not any(x.lower() in low for x in lacks))
        t = data.get("timings") or {}
        engine = "vaani" if data.get("vaani") else ("v1:" + data["vaani_to_v1"] if data.get("vaani_to_v1") else "v1")
        if t.get("first_reply_ms") is not None:
            firsts.append(t["first_reply_ms"])
        if t.get("total_ms") is not None:
            totals.append(t["total_ms"])
        rows.append(ok)
        print(f"{'PASS' if ok else 'FAIL'} {item_id:20} {engine:14} {reply['outcome']:13} first {t.get('first_reply_ms')} "
              f"ms, total {t.get('total_ms')} ms\n     said: {answer[:200]}")
    print(f"\nSUMMARY: {sum(rows)}/{len(rows)} passed | median first words "
          f"{statistics.median(firsts) if firsts else '-'} ms | median total {statistics.median(totals) if totals else '-'} ms"
          " (own-data items: the first turn, before the keypad code)")


if __name__ == "__main__":
    main()
