"""A2: Vaani end to end through the brain's API, with the real search, PII check, mock bank and Bedrock. About 11 LLM calls.

One call, eight turns, as a caller would: a greeting, three product questions (two of them were refused on 20 Dec when
search timed out), own data (the keypad code is read from the dev "SMS"), transactions, a card product question, and a
card block (ADR 0041) that is answered "no" at the confirmation, so the demo card is never changed. Prints per turn:
which engine answered (Vaani or v1, and why), first words time, search wait, LLM first token, cached tokens, and what
was said. Needs AGENT_ENGINE=vaani in brain/.env and the brain restarted.

    Get-Content research\\scripts\\vaani_probe.py | docker compose exec -T brain python -
"""

import json
import re
import urllib.request

API = "http://127.0.0.1:8000/api/v1"
CALLER = "9000000101"  # mock bank demo caller (Ravi)
TURNS = [
    "Hello",
    "What is the interest rate on a recurring deposit?",
    "What documents do I need for a home loan?",
    "FD rate for senior citizens for 2 years?",
    "What is my account balance?",  # -> keypad code, then the answer
    "Show me my last three transactions",
    "Do your credit cards come with airport lounge access?",
    "Please block my debit card for now",  # -> "which card?" (answered in code) -> confirmation -> "no"
]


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
    for n, q in enumerate(TURNS, 1):
        reply = call("POST", "/ask", {"question": q, "session_id": sid})
        show(n, q, reply)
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
        if reply["outcome"] == "confirm" and "block" in q:  # the task stack: a side question, then the block again
            side = call("POST", "/ask", {"question": "Before that, do your credit cards come with airport lounge access?",
                                         "session_id": sid})
            show(n, "(side question while the block waits)", side)
            print(f"    block asked again after the answer: {'back to your earlier request' in side['answer']}")
            show(n, "(no: nothing is changed)", call("POST", "/ask", {"question": "no", "session_id": sid}))
    print("\nRead: every turn but T1 should say VAANI; T2-T4 answered with a figure; T8 department cards, a confirmation\n"
          "question naming the card, nothing done after the no; first words under ~1.5 s.")


if __name__ == "__main__":
    main()
