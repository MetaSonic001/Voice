"""C: whole conversations through the brain's API (real search, PII check, mock bank, Bedrock), back and forth, with a
topic switch in the middle of an action. About 25 LLM calls (tools on) or 6 (tools off).

Three calls when AGENT_TOOLS is on:
  C1  KB question -> card block up to its "Shall I?" -> "I want to take a personal loan" instead of yes/no -> the loan
      is answered and the block is asked again (task stack) -> "no" (the demo card is never changed)
  C2  transactions -> keypad code -> which account? -> the list -> a KB question -> balance (no new code) ->
      card block -> "no"
  C3  Hinglish: KB question -> balance with the code -> card block -> "nahi, rehne do"
When the brain runs with AGENT_TOOLS=off it plays one call instead (T): a KB question is answered; balance, a card
block and a fraud report are each "I can't do that for you on this call" plus a colleague of the right team.

Every product question is one the knowledge base answers, with what the answer must contain. Each turn prints what
the model asked for (its header), what code decided, the task stack before and after, a parked or resumed request,
the reasoning summary when LLM_REASONING_SUMMARY is on, and PASS / FAIL. The full prompt of every turn: /calls (the
turn's "Evidence and timings") or the console's answer details.

    Get-Content research\\scripts\\conversation_probe.py | docker compose exec -T brain python -
"""

# ASCII only (other characters as \u escapes): Windows PowerShell pipes this file as ASCII.
import json
import re
import urllib.request

API = "http://127.0.0.1:8000/api/v1"
RAVI = "9000000101"  # mock bank demo caller: savings ending 4512 and 4521
RUPEE = "\u20b9"
RESULTS: list[tuple[str, bool]] = []
TOKEN = {"x-session-token": ""}


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Content-Type": "application/json", **TOKEN})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.loads(r.read())


def check(name: str, ok: bool) -> bool:
    RESULTS.append((name, ok))
    print(f"    {'PASS' if ok else 'FAIL'}: {name}")
    return ok


def stack(tasks: list | None) -> str:
    if not tasks:
        return "[]"
    return "[" + "; ".join(f"{t['capability']}{' ' + json.dumps(t['args']) if t.get('args') else ''} {t['status']}"
                           f"{' waits ' + str(t['waiting_for']) if t.get('waiting_for') else ''}" for t in tasks) + "]"


def show(label: str, said_by_caller: str, reply: dict) -> dict:
    """Print one turn as the record has it; returns the record's Vaani part (empty for a v1 turn)."""
    data = call("GET", f"/traces/{reply['trace_id']}")["data"]
    v, t = data.get("vaani") or {}, data.get("timings") or {}
    print(f"\n{label} [{reply['outcome']}] caller: {said_by_caller}")
    if v:
        h = v.get("header") or {}
        do = f"@do {h.get('capability')} {json.dumps(h.get('args') or {})}" if h.get("capability") else "no @do"
        print(f"    header   : @dept {h.get('department')} . @lang {h.get('language')} . {do}"
              f"{' . @cannot' if h.get('cannot') else ''}")
        print(f"    decision : {v.get('decision')} {('(' + v['decision_reason'] + ')') if v.get('decision_reason') else ''}"
              f" -> {v.get('department')}")
        print(f"    tasks    : {stack(v.get('tasks_before'))} -> {stack(v.get('tasks_after'))}")
        if v.get("parked") or v.get("resumed"):
            print(f"    stack    : parked={v.get('parked')} resumed={v.get('resumed')}")
        for c in v.get("calls") or []:
            u = c.get("usage") or {}
            print(f"    llm {c['call']}    : {u.get('api')} first token {u.get('ttft_ms')} ms, cached "
                  f"{u.get('cache_read_tokens')} of {u.get('prompt_tokens')}{' (hedged)' if u.get('hedged') else ''}")
            if c.get("reasoning"):
                print(f"    reasoning: {' '.join(c['reasoning'].split())[:400]}")
    else:
        print(f"    engine   : v1 ({data.get('vaani_to_v1') or data.get('tools_off') or 'code: a reply to its own question'})")
    print(f"    first words {t.get('first_reply_ms')} ms | said: {reply['answer'][:260]}")
    return v


def session(caller: str = RAVI) -> str:
    s = call("POST", "/sessions", {"caller_number": caller})
    TOKEN["x-session-token"] = s.get("session_token", "")
    return s["id"]


def ask(sid: str, words: str) -> dict:
    return call("POST", "/ask", {"question": words, "session_id": sid})


def code(sid: str, reply: dict, label: str) -> dict:
    """The keypad code, read from the dev "SMS" (never through the LLM)."""
    found = re.search(r"\b(\d{6})\b", (reply.get("auth") or {}).get("simulated_sms") or "")
    if not check(f"{label}: keypad code asked", reply["outcome"] == "auth_required" and bool(found)):
        return reply
    after = call("POST", "/auth/verify", {"session_id": sid, "code": found.group(1)})["reply"]
    show(f"{label}+code", "[keypad code]", after)
    return after


def to_confirmation(sid: str, reply: dict, label: str) -> str:
    """A card block reached its "Shall I ...?": answers "temporarily or permanently?" (the bank's flow asks it first)
    with "temporarily", and picks the first card if code asks which one."""
    for _ in range(2):
        if reply["outcome"] != "clarify":
            break
        if re.search(r"temporar|permanent|\u0905\u0938\u094d\u0925\u093e\u092f\u0940", reply["answer"], re.I):
            reply = ask(sid, "Temporarily")
            show(f"{label}+type", "Temporarily", reply)
        elif re.findall(r"\b\d{4}\b", reply["answer"]):
            reply = ask(sid, re.findall(r"\b\d{4}\b", reply["answer"])[0])
            show(f"{label}+card", "[the first card's last four digits]", reply)
        else:
            break
    check(f"{label}: confirmation asked before anything changes", reply["outcome"] == "confirm"
          and reply["answer"].rstrip().endswith("?"))
    return reply["answer"]


def c1() -> None:
    print("\n===== C1: KB, then a card block, then a new topic instead of yes or no =====")
    sid = session()
    q = "What is the minimum balance for the AU Platinum savings account?"
    r = ask(sid, q)
    show("C1.1", q, r)
    check("C1.1 Platinum minimum balance 25K (CASA+TD KB)", bool(re.search(r"25\s?K|25,000", r["answer"])))
    q = "Please block my debit card"
    r = ask(sid, q)
    show("C1.2", q, r)
    confirmation = to_confirmation(sid, code(sid, r, "C1.2"), "C1.2")
    q = "Actually, wait. I want to take a personal loan. What is the interest rate on it?"
    r = ask(sid, q)
    v = show("C1.3", q, r)
    check("C1.3 personal loan rate up to 30% (rates at a glance)", "30" in r["answer"])
    check("C1.3 the block is parked, then asked again word for word",
          v.get("parked") == "action" and v.get("resumed") == "action" and r["answer"].endswith(confirmation))
    r = ask(sid, "No, leave the card as it is")
    show("C1.4", "No, leave the card as it is", r)
    check("C1.4 cancelled, nothing changed", r["outcome"] == "cancelled")


def c2() -> None:
    print("\n===== C2: own data, which account, a KB question, balance without a new code, a block, no =====")
    sid = session()
    q = "Show me my last three transactions"
    r = ask(sid, q)
    show("C2.1", q, r)
    r = code(sid, r, "C2.1")
    check("C2.1 code asks which account, by last four digits", "4512" in r["answer"] and "4521" in r["answer"])
    q = "The one ending 4521"
    r = ask(sid, q)
    show("C2.2", q, r)
    check("C2.2 the transactions of the account named", RUPEE in r["answer"] or "Rs" in r["answer"])
    q = "What is the FD interest rate for senior citizens for two years?"
    r = ask(sid, q)
    show("C2.3", q, r)
    check("C2.3 senior 2-year FD 7.50% (rate card)", "7.50" in r["answer"])
    q = "And what is my account balance?"
    r = ask(sid, q)
    show("C2.4", q, r)
    check("C2.4 balance said, no new keypad code", r["outcome"] != "auth_required" and RUPEE in r["answer"])
    q = "Please block my debit card"
    r = ask(sid, q)
    show("C2.5", q, r)
    to_confirmation(sid, r, "C2.5")
    r = ask(sid, "No, don't block it")
    show("C2.6", "No, don't block it", r)
    check("C2.6 cancelled", r["outcome"] == "cancelled")


def c3() -> None:
    print("\n===== C3: Hinglish =====")
    sid = session()
    q = "FD kholne ke liye minimum amount kitna hai?"
    r = ask(sid, q)
    show("C3.1", q, r)
    check("C3.1 FD minimum Rs 1,000 (CASA+TD KB)", bool(re.search(r"1,000|1000|hazaar|\u0939\u091c\u093c\u093e\u0930", r["answer"])))
    q = "Mera account balance kitna hai?"
    r = ask(sid, q)
    show("C3.2", q, r)
    r = code(sid, r, "C3.2")
    check("C3.2 balance said", RUPEE in r["answer"])
    q = "Mera debit card block kar do"
    r = ask(sid, q)
    show("C3.3", q, r)
    to_confirmation(sid, r, "C3.3")
    r = ask(sid, "Nahi, rehne do")
    show("C3.4", "Nahi, rehne do", r)
    check("C3.4 cancelled", r["outcome"] == "cancelled")


def tools_off() -> None:
    print("\n===== T: AGENT_TOOLS=off: KB answers only, everything else to a colleague =====")
    sid = session()
    q = "What is the minimum balance for the AU Platinum savings account?"
    r = ask(sid, q)
    show("T1", q, r)
    check("T1 KB still answered (25K)", r["outcome"] == "answered" and bool(re.search(r"25\s?K|25,000", r["answer"])))
    for n, q in ((2, "What is my account balance?"), (3, "Please block my debit card"),
                 (4, "Someone took money from my account without asking me")):
        r = ask(sid, q)
        show(f"T{n}", q, r)
        check(f"T{n} 'can't do that' and a colleague offered, no keypad code",
              "can't do that" in r["answer"].lower() and not r.get("auth") and "connect" in r["answer"].lower())
        r = ask(sid, "No thanks")
        show(f"T{n}+no", "No thanks", r)


def main() -> None:
    prompt = call("GET", "/agent/system-prompt")
    print(f"system message {prompt['sha']} ({prompt['chars']} characters), departments {prompt['departments']}, "
          f"tools {prompt['tools']}")
    if prompt["tools"] == "off":
        tools_off()
    else:
        c1()
        c2()
        c3()
    passed = sum(ok for _, ok in RESULTS)
    print(f"\nSCORE: {passed}/{len(RESULTS)} checks passed")
    for name, ok in RESULTS:
        if not ok:
            print(f"  failed: {name}")


if __name__ == "__main__":
    main()
