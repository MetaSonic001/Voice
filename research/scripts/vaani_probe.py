"""A2: Vaani end to end through the brain's API, with the real search, PII check, mock bank and Bedrock. About 11 LLM calls.

One call, eight turns, as a caller would: a greeting, three product questions, own data (the keypad code is read from
the dev "SMS"), transactions, a card product question, and a card block (ADR 0041) with a side question while it
waits, answered "no" at the confirmation, so the demo card is never changed. Since 22 Dec every product question is one
the knowledge base answers (Sample Questions/Knowledge Base), with the answer it must contain: a refusal is a fault,
never "right because it isn't in the KB". Each turn ends PASS or FAIL, with a score at the end. Prints per turn:
which engine answered (Vaani or v1, and why), first words time, search wait, LLM first token, cached tokens, and what
was said. Needs AGENT_ENGINE=vaani in brain/.env and the brain restarted.

    Get-Content research\\scripts\\vaani_probe.py | docker compose exec -T brain python -
"""

# Every character in the code is ASCII (others written as \u escapes): Windows PowerShell pipes this file as ASCII,
# so a "₹" typed here would arrive as "?" (office A2 v3, 22 Dec: a broken pattern stopped the run at T4).
import json
import re
import urllib.request

API = "http://127.0.0.1:8000/api/v1"
CALLER = "9000000101"  # mock bank demo caller (Ravi)
# (caller's words, what the reply must contain: a pattern, and where the KB says it)
TURNS = [
    ("Hello", None),  # code's greeting, no LLM call
    ("What is the minimum balance for the AU Platinum savings account?", r"25\s?K|25,000"),  # CASA+TD KB: Rs 25K AMB
    ("What is the minimum amount to open a recurring deposit?", "(\u20b9|Rs\\.?\\s?)100\\b"),  # CASA+TD KB: Rs 100
    ("FD rate for senior citizens for 2 years?", r"7\.50%"),  # rate card: 18 months 1 day to 24 months, senior 7.50%
    ("What is my account balance?", "\u20b9"),  # -> keypad code, then the balances (mock bank)
    ("Show me my last three transactions", r"transaction"),  # -> which account? -> the list (mock bank)
    ("Do your credit cards come with airport lounge access?", r"lounge"),  # CC KB: Ananta, Zenith+, ... with visits
    ("Please block my debit card for now", None),  # -> confirmation -> side question -> asked again -> "no"
]
SIDE = ("Before that, what is the processing fee for a gold loan?", r"750")  # Assets KB: up to Rs 750
RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, ok))
    print(f"    {'PASS' if ok else 'FAIL'}: {name}")


TOKEN = {"x-session-token": ""}  # the session's access token, issued when it is created (migration 016)


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", **TOKEN})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def show(n: int, question: str, reply: dict) -> None:
    data = call("GET", f"/traces/{reply['trace_id']}")["data"]
    t, v = data.get("timings") or {}, data.get("vaani") or {}
    engine = "VAANI" if v else f"v1 ({data.get('vaani_to_v1') or 'engine off?'})"
    llm = data.get("vaani_llm") or [data.get("answer_llm") or {}]
    print(f"\nT{n} {engine:22} {reply['outcome']:13} | {question}")
    print(f"    first words {t.get('first_reply_ms')} ms, total {t.get('total_ms')} ms | search wait "
          f"{t.get('search_wait_ms')} ms (ready={ (data.get('vaani_search') or {}).get('ready') }) | "
          f"LLM first token {[x.get('ttft_ms') for x in llm]} ms, cached {[x.get('cache_read_tokens') for x in llm]} "
          f"of {[x.get('prompt_tokens') for x in llm]} | PII {t.get('pii_ms')} ms")
    if any(x.get("hedged") for x in llm):  # a second copy was sent because the first word was slow (LLM_HEDGE_AFTER_MS)
        print(f"    hedged: second copy sent, winner {[x.get('hedge_winner') for x in llm]} (0 = the first copy)")
    if v:
        print(f"    dept {v.get('department')}, capability {v.get('capability')}, slots {v.get('slots_used')}, "
              f"dropped {v.get('dropped')}")
    print(f"    said: {reply['answer'][:220]}")
    apis = {x.get("api") for x in llm if x.get("api")}
    if apis:
        print(f"    Bedrock route: {', '.join(sorted(apis))}")
    if v and (reply["outcome"] == "refused" or v.get("second_header")):  # why a refusal happened, from the record
        print(f"    second call header: {v.get('second_header')}")
        for p in v.get("passages_seen") or []:
            print(f"      [{p['from']}] {p['doc']} > {p['section']} (score {p['score']}) {p['note']}")


def main() -> None:
    session = call("POST", "/sessions", {"caller_number": CALLER})
    sid, TOKEN["x-session-token"] = session["id"], session.get("session_token", "")
    print(f"session {sid}")
    for n, (q, expect) in enumerate(TURNS, 1):
        reply = call("POST", "/ask", {"question": q, "session_id": sid})
        show(n, q, reply)
        if n == 1:
            check("T1 greeting in code", reply["outcome"] == "smalltalk")
        if reply["outcome"] == "auth_required":
            sms = (reply.get("auth") or {}).get("simulated_sms") or ""
            code = re.search(r"\b(\d{6})\b", sms)
            if not code:
                print("    no dev SMS code shown (AUTH simulated SMS off?): stopping here")
                return
            ok = call("POST", "/auth/verify", {"session_id": sid, "code": code.group(1)})
            reply = ok["reply"]
            show(n, "(keypad code entered)", reply)
        if reply["outcome"] == "clarify" and (digits := re.findall(r"\b\d{4}\b", reply["answer"])):
            reply = call("POST", "/ask", {"question": digits[0], "session_id": sid})  # "which card?": read in code
            show(n, f"(card {digits[0]})", reply)
        if expect:
            check(f"T{n} {q[:50]}", bool(re.search(expect, reply["answer"], re.I)) and reply["outcome"] != "refused")
        if "block" in q:
            check("T8 card confirmation asked", reply["outcome"] == "confirm")
        if reply["outcome"] == "confirm" and "block" in q:  # the task stack: a side question, then the block again
            side = call("POST", "/ask", {"question": SIDE[0], "session_id": sid})
            show(n, "(side question while the block waits)", side)
            check("T8 side question answered", bool(re.search(SIDE[1], side["answer"])))
            check("T8 block asked again after it", "back to your earlier request" in side["answer"].lower())
            no = call("POST", "/ask", {"question": "no", "session_id": sid})
            show(n, "(no: nothing is changed)", no)
            check("T8 'no' cancels it", no["outcome"] == "cancelled")
    print(f"\nA2 score: {sum(ok for _, ok in RESULTS)}/{len(RESULTS)} pass")
    for name, ok in RESULTS:
        if not ok:
            print(f"  FAIL {name}")
    print("Also read: every turn but T1 on VAANI, 'Bedrock route', cached tokens from turn 3, first words under ~1.5 s.")


if __name__ == "__main__":
    main()
