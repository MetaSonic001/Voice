# How it works today, how it will work, and what is really new

Written for the tech team's questions (20 Dec 2026). This is the **target** design; what is built so far is in ADR 0040
and ADR 0041 (not yet built from §2: the task stack across topic switches, the structured rate table, the report of
which sentences the caller actually heard). Short answer: **most building blocks exist; what changes is who
decides and how many steps a turn takes.** About 85–90% of the repository stays. The part that decides each turn
(about 8,000 lines) is rebuilt as about 3,000–4,000 lines, much of it moved from existing code.

## 1. One turn today (v1)

```
Caller speaks → Pipecat (Silero + pre-roll + Sarvam STT, Smart Turn) → brain link → conversation.py
 1. Fast paths in code: keypad code, small talk (regex), bare yes/no to the open question
 2. LLM call 1 "understanding" (understand.md, ~3.5k tokens): fills a long form: language, opener, requests[kind,
    topic, detail from 37 values, product, amount, period...], facts, risk, department, search_query_en
 3. Code "corrects" the form: 50 regexes in understanding.py (phrase patches from past calls)
 4. Code routes on the form:
      kind=personal → verify → bank read → personal.py template (148 fixed sentences × 3 languages)
      kind=action/issue/human → journeys.py / flows.py fixed sentences and steps
      kind=general → search (embedding + pgvector + FTS) → LLM call 2 "answer" (answer_rules.md) → figure check
      opener (written by call 1) is spoken while call 2 runs
 5. Sentences are checked and sent to Pipecat one by one → Sarvam TTS
 State: pending question holders, agenda (several requests), facts (whole call), last 6 turns
```

Why it became like this (not mistakes one by one, a chain):

| Cause | Effect |
|---|---|
| Built first on Groq's free model, which misread often | Code regexes were added to fix its readings |
| Fear of invented figures in a bank | Every own-data reply became a template; the LLM was kept away from data |
| Fixing each bad call where it happened | Phrase-level rules piled up (incident-dated comments in 5 files) |
| The PM editor (ADR 0035) | A third way of replying (flows) next to templates and the LLM |

Each step was reasonable alone. Together they give three reply engines, a closed list of 37 own-data details (a
question outside it cannot be answered), and two LLM calls in a row on most product questions.

## 2. One turn in the new design (v2)

```
Caller speaks → Pipecat (unchanged)
   while the caller talks or Smart Turn holds:
     - early understanding (exists) and, if the search gate says so, an early search (new)
 1. Fast paths in code (exists, kept): keypad, bare yes/no/number to the open question, greeting, silence
 2. PII masking of the words (exists)
 3. ONE LLM call, streamed (replaces calls 1 and 2 on most turns). It gets:
       [cached] persona, rules, output format, department index, capability list
       [cached per department] the current department's rules
       [dynamic] call memory, task stack, open question, the caller's holdings index, early search passages, last turns
    It returns, as a stream of typed pieces:
       a) the answer, as text + slots ({fd.2.maturity_date}), and/or
       b) a capability request (args) with a short bridge line ("Let me check your last five transactions")
 4. Policy in code (exists partly, made general): verified? consent? people-only? fraud first? task state allows it?
 5. Capability runs (bank read, search, card action, ticket, handover). The bridge line is being spoken meanwhile.
 6. If the result needs explaining: a second, smaller call with only that department's rules. Simple results
    (card blocked) use a fixed line, no second call.
 7. Render: code fills slots from trusted data; checks (figures, PII, action status) → Pipecat → TTS
 8. Update the task stack and call memory with what was actually spoken
```

## 3. Today vs new, part by part

| Part | Today | New | Status |
|---|---|---|---|
| Voice (Pipecat, Silero, pre-roll, Smart Turn, Sarvam, barge-in, keypad) | Works | Same | **Exists** |
| Fast paths without LLM | smalltalk.py, confirm.py, yes/no reader | Same, tidied | **Exists** |
| Early work while the caller pauses | Early understanding | + early search with a gate | **Exists**, extended |
| Filler while waiting | Opener written by call 1, only for KB answers | Bridge line for any capability call | **Exists** (narrow), generalised |
| Understanding | 57-line form, 37-value detail list, 50 regex fixes | Capability + arguments + dialogue act; no form, no regex patches | **Rewrite** |
| Answer for product questions | Call 2 after call 1 | Same call when early passages fit | **Changed** |
| Own-data answers | 148 templates | LLM text + slots; code fills values | **New** (renderer); computations **move** from personal.py |
| Actions (block card, controls) | journeys.py + flows.py + capabilities.py (3 entries) | Capability registry (~12 entries, schemas) | **Exists partly** (3 → 12) |
| Policy (verified, consent, people-only) | Inside the routing code | One policy module checked before every capability | **Exists**, moved into one place |
| Several requests, topic switch | agenda.py + pending holders + regexes | Task stack owned by code | **Rewrite** (agenda logic reused) |
| Memory of the call | facts (whole call) + last 6 turns | + a one-line ledger per past turn, task outcomes | **Exists**, extended |
| Figure check | KB answers | KB answers + slots for own data + action status check | **Exists**, extended |
| Search | bge-m3 + pgvector + FTS + RRF | Same + structured rate table | **Exists** + rate table **new** |
| Audit, call record, metrics, judge, red team, test framework, /testing | Works | Same + new trace fields (D13) | **Exists** |
| PM: releases, canary, sentence editing | Works | Kept, untouched; playbooks later | **Exists** |
| Kill switch | None found | Agent-off switch → handover / callback | **New** (small) |
| ZDR check on Bedrock | None | Startup check of the account's retention mode | **New** (small) |

**Rough size of new work:** agent turn + output parser (~600 lines), slot renderer + checks (~500), task stack + call
memory (~500), capability registry wrapping existing reads (~800, mostly moved), policy module (~300, mostly moved),
search gate + early search (~200), prompts per department (text), the ~150-conversation set (data), tests for each.

## 4. The tech team's questions

### 4.1 "Not every question needs a KB search. Let the agent decide."

Agree that not every turn needs a search. But **if the LLM is the only one that can start a search, every product
question pays a second Bedrock round trip** (~1–2 s, the very thing we are removing): call → "search" → wait →
call again. Product questions are the most common calls.

So both decide, at different times:

| Who | When | Rule |
|---|---|---|
| Code (search gate, cheap, no LLM) | While the caller is still speaking, once | Search early only if: ≥ 4 words; not an answer to an open yes/no/number question; not keypad, greeting or small talk; not purely own-data ("my balance", "mera FD") unless the scope is products. At most 2 early searches per turn; the second only if the words changed a lot. Cancel if the final words differ |
| The LLM | In its one call | If early passages are there and fit: answer. If not there or not fitting: call `kb_search` with its own query (English rewrite) → second call |

Measured on real calls afterwards: how often early passages were used (target ≥ 70% of product turns) and how often
the LLM searched again. If the gate wastes CPU, tighten it.

Caveat from our own logs: **search itself is the current bottleneck** on the office laptop (embedding 5–27 s in the
smoke run, `baseline.md`). Early search hides about 0.3 s when search is healthy; it cannot hide 20 s. Fix search first.

### 4.2 "How does one streamed call work? What is static, what is dynamic? Won't the prompt overflow?"

| Part | What | Size (est.) | Cached? |
|---|---|---|---|
| Static | Persona, language rules, slot rule, output format, safety rules | ~1,500 tokens | Yes, always the same |
| Static | Department index: one line each (10 departments) | ~200 | Yes |
| Static | Capability list: name, one-line purpose, argument schema (~12 now) | ~800 | Yes |
| Per department | Rules and playbook of the current department | ~300–600 | Yes, one cache entry per department |
| Dynamic | Call memory: language, verified, caller facts (senior citizen, tenure asked), open question, task stack top 3 | ~200 | No |
| Dynamic | Holdings index after verification: names and slot ids, **no values** ("acct.1 savings ••1234; fd.1; fd.2; card.dc1 debit active") | ~150–300 | No |
| Dynamic | Ledger: one line per earlier turn ("T1 FD rate 2y senior → answered") | ~15 per turn | No |
| Dynamic | Last 4 turns word for word | ~400 | No |
| Dynamic | Early search passages (top 4, trimmed) | ~800 | No |
| **Total** | | **~4,500–5,000** | ~2,500–3,000 cached |

Today's understanding call is ~3,500 tokens and the answer call 1,200–3,000; the smoke run already got 43% from the
cache. Bedrock caches a stable prefix of 1,024+ tokens automatically for GPT-5.6, so the order must be: static first,
then department, then dynamic.

**If tools grow** (say 50+): keep in the static list only the current department's full schemas plus a one-line index
of the rest and a `switch_department` capability. Not needed at 12.

**The fact sheet is not the customer's whole data.** It is an index of what they hold, with slot ids, no values (D2).
Values stay in code. Transactions are never in it: they are a capability with filters (period, amount, keyword).
For the mock bank the whole customer is read once after verification (~0.15 s) and kept in code; a real bank adapter
would read the summary first and details on demand.

### 4.3 "A long call: turn 12 refers to turn 1. How does the agent know?"

Three layers, none of which needs the whole history:

1. **Caller facts** (exists): things that stay true all call (senior citizen, NRI, preferred language, the FD tenure
   they asked about) are kept as structured facts and sent every turn.
2. **Ledger** (new): one short line per past turn, topic and outcome, with slot ids of figures said
   ("T1 FD rate, 2 years, senior → told {rate.fd.2y.senior}"). 50 turns ≈ 750 tokens.
3. **Last 4 turns word for word** (exists as 6 turns today).

So at turn 12, "and what was that rate again?" finds T1 in the ledger, and the slot re-renders the same figure.
Calls rarely pass 20 turns; if one does, older ledger lines are merged by topic.

### 4.4 "Bridge line + parallel tool call, then a second LLM call?"

Yes, and the bridge is written by the LLM in the same call (it already writes the opener today), so it fits the
question ("Let me check your FD maturity date"). As soon as the capability request appears in the stream:

```
t=0      call streams: bridge text → spoken at once (TTS ~250 ms)
t=0      code: policy check → capability runs (bank read ~0.15 s, search ~0.3 s)
t≈1.5 s  bridge finishes playing; the result is ready
         simple result → fixed or slot line, no LLM
         result needing explanation → second call (department scope, small, cached) → speaks
```

The caller hears speech within ~1 s and the answer follows without a gap. If the capability is slow, a second short
line ("still checking") at 3 s; at a hard timeout, an honest "I could not get that just now" (D12).

### 4.5 Multi-agent (orchestrator + specialist agents) vs scoped single agent

**We are describing the same structure with different words.** Department = specialist. The difference is only how
many LLM calls a turn takes, and that is what decides latency:

| | Orchestrator → specialist agents | Scoped single agent (this plan) |
|---|---|---|
| Specialisation | Each specialist: own prompt, tools, rules | Each department scope: own rules, tools, locked lines |
| Calls per normal turn | **2 always**: orchestrator, then specialist | **1**: the call already runs with the current scope loaded |
| Switching department | Orchestrator picks another specialist (same cost) | The call sees the department index and the capability list; it can answer, call a tool, or switch (switch turns cost a second call) |
| Latency at our Bedrock numbers | 2 × ~0.8–1.2 s first token, every turn | 1 × ~0.8–1.2 s on most turns |
| Shared state on switch | Must be passed between agents | One call memory, one task stack, always there |

Note: **v1 already is the two-call design** (understanding = orchestrator, answer/templates = executor). Moving to an
orchestrator + specialists keeps today's latency. What LiveKit (a voice-agent framework) documents: start with one agent and tools; a
"handoff" (switch of agent) is worth its overhead only when a step needs different instructions, tools or access
controls, and it can be done **in the same session by swapping instructions and tools**, which is exactly a scope
switch. OpenAI's Agents SDK handoffs work the same way.

What we take from the team's idea: **each department is built, tested and versioned like its own specialist**. Built
on 21 Dec (ADR 0041): a package `brain/app/departments/<name>/` (manifest and its own capabilities), its playbook
`brain/content/departments/<name>/playbook.md` (text stays in content, approved apart from code), and its tests in
`tests/unit/brain/departments/`. Pilot: deposits, cards (with block, unblock and controls), loans, digital,
investments, general. Fraud, payments, sales, priority and complaints are still v1's. We can call them "specialist
agents" in documents; in code they are scopes, not separate LLM hops.

(Correction, 21 Dec: this section first described an `agent/departments/fraud/` folder holding code and text together.
That was never built: text and code are approved and released differently, so they are two folders mirrored by name.)

### 4.6 "What is the call state? A class? What is stored and what is sent?"

A Python dataclass in `agent/state.py`, saved to Postgres after every turn (today: `sessions.state` JSON plus columns
for auth, pending, facts, which stay):

```python
@dataclass
class CallState:
    language: str
    verified: bool
    customer_ref: str | None        # never sent to the LLM
    facts: dict                     # caller facts, whole call (exists)
    tasks: list[Task]               # stack; top = current (new; replaces pending holders + agenda)
    open_question: OpenQuestion | None   # what we last asked, for code fast paths (exists as "pending")
    ledger: list[str]               # one line per past turn (new)
    holdings: Holdings | None       # index for the LLM; values kept in code only (new)
    department: str                 # current scope (new)

@dataclass
class Task:
    capability: str; args: dict
    status: str                     # open | waiting_answer | waiting_consent | waiting_code | done | failed | unknown
    guarded: bool                   # leaving needs the caller's OK
    result_ref: str | None          # where the trusted result is kept
```

Sent to the LLM: a rendered text view of language, facts, open question, the top 3 tasks, the ledger, the holdings
index. Never sent: customer ids, values (unless an approved exception, D2), OTP/PIN, raw bank responses.

### 4.7 "Barge-in: what is remembered?"

The record already stores interrupted turns. New rule: the ledger and history keep **only the sentences that were
actually played**. Pipecat speaks sentence by sentence, so it can tell the brain which sentence was playing when the
caller cut in; that report is new wiring (to check how much of it the barge-in code already has). A question or disclosure that
was never heard is not counted as said.

## 5. "Copy the code base into a new folder" (Vaani)

The aim is right: the current stack keeps running untouched as the fallback, while the new one is built and compared.
A plain copy has a cost: two code bases drift, and a fix in one is forgotten in the other ("no double code").

**Recommended: a git worktree.** It is a separate folder on its own branch (`vaani`), with the same history, made in
one command. The old folder stays on `main`; nothing there changes. When v2 wins, the branch is merged and the old
paths are deleted.

| Need | How |
|---|---|
| Separate folder | `git worktree add ..\Voice-vaani -b vaani` |
| Separate containers and database | `docker compose -p vaani ...` (Docker prefixes containers and volumes with the project name) and ports from `.env` (8100/3100 instead of 8000/3000; one small compose change on the branch) |
| Reorganised folders | `brain/app/agent/` (the engine), `brain/app/departments/` and `brain/content/departments/` (ADR 0041, 21 Dec; until then this row wrongly said the content folder existed) |
| Same tests | The `tests/` folder comes along; the conversation set runs against either stack |
| Fallback | `main` folder, its containers, untouched |

**Office laptop caution:** Docker there has ~7.4 GB of memory, and each brain loads bge-m3 and the PII model. Two
brains at once is exactly what the smoke run did (a second brain inside the test container), and embedding went to
5–27 s. **Run one stack at a time** (stop one, start the other: one command each). EKS UAT gets its own pod per stack
when needed.
