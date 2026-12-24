# Vaani, explained in full: what we built, why, what broke, what we fixed, and how it works now

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0006).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

> **Since 23 Dec (ADR 0006):** every department is on the agent, including fraud, payments, complaints, sales and a
> transfer to a person. Where this document says a turn "goes to v1", or that fraud words are caught before the model, or
> that only card questions are "guarded", read ADR 0006 instead.

Written 23 Dec 2026, branch `vaani` at `adb920a`. One document for the whole story. It pulls together
`architecture-explained.md` (the design, 20-21 Dec), `vaani-office-findings.md` (the office runs, 21-22 Dec),
`baseline.md` (v1's measured numbers) and the tracker, and adds everything since (22-23 Dec).

Plain words first, details after. Where something was not measured, it says so.

Contents
1. The short version
2. Where we started: how v1 answers a turn, and what was wrong with it
3. Every bottleneck, its cause, and what we did
4. The new method: the ideas behind Vaani
5. The parts: every file, old and new, and what it does
6. One turn, step by step, with exactly what is sent to the model
7. Three worked examples (a product question, own data, a card block with a topic switch)
8. The prompt: sizes, caching, and "are we overloading the context?"
9. The search (RAG) in depth: how it works, why it failed, why it works now, is it good enough
10. Every test we ran, in order, with the results and what we did next
11. What we researched, what we adopted, what we rejected
12. Do we rely too much on the LLM? Hallucination risk, honestly
13. catalog.json and the old code: is the revamp done?
14. What is still open

---

## 1. The short version

**What it is.** Vaani is a new conversation engine inside the same brain. It replaces v1's "understand first, then
answer" design (two LLM calls in a row, a long form, many regex patches) with **one streamed LLM call per turn**.

- That one call reads the caller's words and writes a short header: which department, which language, and optionally
  "run this capability" (`@do`) or "I can't answer from these passages" (`@cannot`).
- After the header it writes the words to say.
- **Code reads the header before any word is spoken** and decides what is allowed (policy). Code also fills every
  figure about the caller's own accounts, runs every bank action through v1's tested journeys, and checks every
  sentence before it is said.

**The rule that has not changed:** the LLM understands and phrases; code decides routing, permissions, bank calls and
whether an action is allowed; no figure is ever invented.

**Where it stands (office, Bedrock GPT-5.6 Luna, CPU only, 23 Dec):**

| | Vaani | v1 (same questions, 22 Dec) |
|---|---|---|
| B2: 15 KB-backed and own-data questions | **14/15** | 11/15 |
| Median time to first words (text turn, no voice) | **804 ms** | 1,323 ms |
| Median time to the whole reply | **841 ms** | 1,888 ms |
| Conversation script: 3 multi-turn calls, 18 checks | **17/18** | not run |
| `AGENT_TOOLS=off` (KB only) | 4/4 | — |

Two fixes made after that run (23 Dec, `adb920a`) pass offline and are not yet run on Bedrock.

**Is it a revamp of everything?** No. It revamps the **conversation core** for six departments (deposits, cards,
loans, digital, investments, general). Fraud, complaints, payments, sales, priority banking and handover still run on
v1. The keypad code, the card journey, the fixed sentences (`catalog.json`) and the search are **shared**, on
purpose. Section 13 says exactly what is old, what is kept on purpose and what is left.

---

## 2. Where we started: how v1 answers a turn, and what was wrong with it

### 2.1 One turn in v1

```
Caller speaks → Pipecat (Silero voice detection, Sarvam speech-to-text, Smart Turn decides "finished")
  → conversation.py
 1. Fast paths in code: keypad code, thanks/bye/hello, a bare yes/no to the open question
 2. LLM call 1, "understanding" (prompt understand.md, ~3.5k tokens): fills a long form:
    language, opener, requests[kind, topic, detail (one of 37 values), product, amount, period...], facts, risk,
    department, an English search query
 3. Code "corrects" the form with ~50 regexes (understanding.py, 798 lines): phrase patches from past calls
 4. Code routes on the form:
      kind = personal → keypad check → bank read → one of 148 fixed templates (personal.py) × 3 languages
      kind = action / issue / human → journeys.py or flows.py: fixed steps and sentences
      kind = general → search (embedding + pgvector + Postgres full text) → LLM call 2 "answer" → figure check
      the opener written by call 1 ("Let me check") is spoken while call 2 runs
 5. Sentences are checked and sent to Pipecat one by one → Sarvam text-to-speech
```

### 2.2 Why it became like that

Nobody designed it to be complicated. It grew, one reasonable step at a time:

| Cause | Effect |
|---|---|
| Built first on the LLM's free model, which misread often | Regexes were added to correct its readings |
| Fear of invented figures in a bank | Every own-data reply became a fixed template; the LLM never saw data |
| Each bad call fixed where it happened | Phrase-level rules piled up (dated incident comments in 5 files) |
| The PM editor for flows (ADR 0011) | A third way of replying, next to templates and the LLM |

Together: **three reply engines**, a closed list of 37 own-data details (a question outside the list cannot be
answered), and **two LLM calls in a row** on every product question.

### 2.3 What we measured on v1 (19-20 Dec, office laptop)

| Test | Result |
|---|---|
| L1: 8 product questions | Turns took **5.9-8.2 s**; the first took **26 s** (Bedrock silent for 21 s, the hedge copy won) |
| S1: where the time went | PII model ~1.6 s → understanding LLM ~1.2-1.5 s → search **3.0 s = the timeout** (embedding too slow) → answer LLM first word 0.75-1.65 s, **all one after another** |
| Accuracy in L1 | 7 of 8 turns searched with keywords only (the meaning search timed out). Home-loan documents and RD rate refused; minimum balance and card annual fee got a question back |
| B1a: smoke pack, first run on Bedrock | 22/24 passed; turn time P50 3.5 s, P95 11.7 s |
| AU's vendor recordings | They answer in 2.8-3.6 s, evenly. Our target: P50 ≤ 1.5 s, P90 ≤ 2.5 s |

So v1's problems were **speed** (work done in series, a slow search, two LLM calls) and, partly because of that,
**accuracy** (a search that timed out leaves the answer step with weak passages).

---

## 3. Every bottleneck, its cause, and what we did

In the order they were found. "Where" is the file that changed.

### 3.1 Speed

| # | Bottleneck | Real cause (how we found it) | Fix | Where | Result |
|---|---|---|---|---|---|
| S-1 | Search took ~3 s and timed out | bge-m3 on 8 threads stalls when the PII model shares the process: threads wait for the slowest one, spinning. Measured: 8 threads 320 ms → 4,086 ms spikes after the PII model loads; 4 threads 190-260 ms, stable | `SEARCH_THREADS=4`, `PII_THREADS=2` (EKS: 2 and 1) | config, PII guard | Slow embeddings rare when one stack runs |
| S-2 | First query after idle 3-4.5 s | Windows trims the idle Docker VM's memory; the next query reads 2.2 GB of weights back | Keep the embedder warm at call start and every 60 s while idle | retrieval | Office only; EKS has its own memory |
| S-3 | Embedding 5-27 s on some runs | Two brains (v1 and Vaani stacks) running at once on 7.4 GB | Run one stack at a time on the office laptop | procedure | Gone when one stack runs |
| S-4 | Everything in series: PII → understanding → search → answer | v1's design | Vaani: search and PII check start **at once**, even during the end-of-turn wait ("prepare"); one LLM call, not two | `agent/search.py`, `conversation.py` | First words ~0.8-1.0 s median |
| S-5 | Two LLM calls per product question | Understanding then answer | One call that both understands and answers; a second call only when a capability ran | `agent/turn.py` | See section 10 |
| S-6 | The fixed prompt was never reused across turns on Bedrock | ConverseStream can't put a cache breakpoint for GPT-5.6; Bedrock's automatic cache only hits when a request starts with a whole earlier request. Found by reading Bedrock's caching page and the model card, then measured: 0 cached tokens on every first call | Bedrock **Responses API** with a breakpoint after the system message; ConverseStream kept as automatic fallback | `adapters/bedrock.py` | ~3,580 cached tokens on every first call from turn 2. Same speed (route test 944 vs 988 ms), cheaper (cached input costs a tenth) |
| S-7 | "Hello" took an LLM call (1.5 s) | Only thanks/bye went to code | Plain greetings answered in code | `policy.py`, `smalltalk.py` | 37-147 ms |
| S-8 | Transactions needed a second LLM call to read out | The model phrased the rows | Code reads the rows with v1's own sentences | `deposits/transactions.py` | One call fewer; amounts always said |
| S-9 | A slow Bedrock reply (1.7-5.7 s first token in some runs) | At Bedrock that moment: both hedged copies were slow | Hedging kept (a second copy after 1.8 s); not fixable in our code | `adapters/bedrock.py` | Open: watch on EKS |

### 3.2 Accuracy

| # | Failure | Real cause | Fix | Where |
|---|---|---|---|---|
| A-1 | Gold-loan fee refused | Keyword search ranked by repeats (`ts_rank_cd`): passages saying "gold loan" ten times beat the fee table that has each question word once. The table came 23rd by keywords, 7th fused: cut | Rank keyword hits by **how many different question words** they contain, then the old score | `services/retrieval.py` (shared with v1) |
| A-2 | 2-year senior FD rate refused | The rate card's FD table is stored as 4 near-identical chunks; the chunk with the 2-year row ranked 5th; only 3 rate-card chunks reached the model | For a deposits question naming a tenure, code adds the one ranked chunk that holds the row covering it | `departments/deposits/tenure.py` |
| A-3 | "Lounge access on your credit cards?" refused with the answer in front of it | Passages describe single cards; the model read "your cards" as all of them | Prompt rule: a group question is answered by its members | `content/prompts/agent.md` |
| A-4 | Swadesh savings rate refused (both engines) | A source rule kept only rate-card passages for any rate question. The card's Swadesh row has no rate (the slabs sit in a merged cell under another row), so the guide's "up to 6.75%" was dropped | The rate card wins only when it states the **named** product's rate | `services/kbmeta.py` (shared with v1) |
| A-5 | "Highest senior FD rate" said 7.50% (truth: **7.75%**) | The model saw only the last of the 4 table chunks and took its highest row | Prompt rule: say highest or lowest only if a passage states it or the whole table is seen; else ask the tenure. (The proper fix, whole tables, needs re-chunking: section 14) | `agent.md` |
| A-6 | "13-month FD rate" answered with "domestic, NRE or NRO? callable?" | The playbook made the model ask about every variant | Default: domestic, callable, under ₹3 crore, regular and senior together, unless the caller says otherwise (**PM to confirm**) | `deposits/playbook.md` |
| A-7 | A re-search refused with the answer in passage [1] | The model's search words were close to the caller's, so the same chunks came back and were shown **twice**; the model then wrote `@cannot`. Also a stray `@do not` line made code refuse | Show only passages the model hasn't seen, say how many repeat; ignore a `@do` that names no capability | `agent/turn.py`, `agent/prompt.py` |
| A-8 | Hindi reply was only "I'll look up the right information" | A "let me check" line with no `@do` behind it ran nothing, and was said as the answer | Drop such a line (refusal instead); the Hindi and Hinglish patterns allow words in between | `agent/checks.py`, `turn.py` |
| A-9 | Transactions said without amounts ("one UPI pending, two POS...") | The model summarised | Code says the rows (S-8) | `deposits/transactions.py` |
| A-10 | "Which account?" asked as "the first or the second one?" | The model wrote the question | Code asks, naming each account by kind and last four digits | `deposits/transactions.py` |
| A-11 | Balance answered with "which account?" | Prompt | Prompt: read every account (up to three), never ask which for a balance | `agent.md` |
| A-12 | "Both accounts" not possible | Not supported | `account: "all"`, rows merged newest first, each with its account | `deposits/transactions.py` |

### 3.3 Conversation (multi-turn)

| # | Failure | Cause | Fix | Where |
|---|---|---|---|---|
| C-1 | Side question during "Shall I block your card?" lost the block | v1 took the turn and re-asked only sometimes | **Task stack**: the open question is parked, the side question answered, then "Now, back to your earlier request." + the same question word for word | `agent/memory.py`, `turn.py`, `cards/__init__.py` (`guarded`) |
| C-2 | The parked question was said as "(customer information was handled by the verified banking workflow)" | The parked text was taken from history, where journey answers are replaced by that privacy placeholder | The open question carries its own words; placeholders are never said | `services/journeys.py`, `turn.py` |
| C-3 | "No, leave the card as it is" at "temporarily or permanently?" was not a cancel | That branch only took a "no" of up to 5 words | A "no" with no new request after it cancels | `services/journeys.py` |
| C-4 | After the keypad code: "I don't have the details" (block lost) | The model wrote `@do resume` ("carry on"), but nothing was parked: the block was waiting for the code | `resume` at that moment runs the request that waited for the code | `agent/turn.py` |
| C-5 | "Please block my debit card" taken as yes to "shall I connect you?" | v1's yes reader counts "please" as yes | A yes sentence that carries a new request is a new request | `services/conversation.py` |
| C-6 | A short new question during an open offer got the offer again | v1 treated ≤ 6 words as about the open question | A question naming another topic is new, even when short | `services/conversation.py` |
| C-7 | A lost card in Hinglish ("mera card kho gaya") could reach the cards department | Fraud word list missed it | Words added (for v1 too), and `card_action` carries a reason: lost or stolen goes to v1's fraud journey | `services/guard.py`, `cards/actions.py` |

### 3.4 Tests themselves

| Fault | Fix |
|---|---|
| Office scripts asked things the KB doesn't hold, so a refusal could be "right" | Every question is one the KB answers, with the answer it must contain |
| Results read by eye | Each item prints PASS/FAIL and a score |
| "₹" arrived as "?" (PowerShell pipes files as ASCII) | Scripts ASCII-only, `\u` escapes |
| The probe expected the card confirmation at once | It now answers "temporarily or permanently?" and "which card?" first, as the real journey asks |
| FD max expected 7.60% / 7.90% | The true table maximum is 7.75% |
| Hindi minimum balance passed with no answer | It now needs a figure or a question |

---

## 4. The new method: the ideas behind Vaani

1. **One call understands and answers.** The model writes a 2-4 line header, then the words. Code reads the header
   after ~10-20 tokens, before any word is spoken, and decides. (Why lines and not JSON: section 11.)
2. **The model never decides access.** `policy.decide` checks the department exists and is on, the capability belongs
   to it, the caller is verified when needed, and the arguments are readable. Fraud words go to v1 **before** the model.
3. **Own figures are slots.** The model writes `{acct.1.balance}`; code puts in ₹82,350. The model never sees a
   balance, an account number or a name. It sees an **index**: "acct.1: savings, Digital, ending 4512" (no values).
4. **Every sentence is checked before it is said.** Unsafe text dropped; every number must appear in a passage, the
   caller's data or the caller's words (figure check); slot names must exist. A failing sentence is dropped, never fixed.
5. **Bank changes are code's.** `card_action` does not block anything. It starts v1's card journey: which card,
   temporary or permanent, the fixed confirmation line; the caller's "yes" is read by code, which blocks with an
   idempotency key, reads it back, writes the audit event and says the reference.
6. **Departments are packages.** Each is a folder of code (`app/departments/<name>/`) and a playbook
   (`content/departments/<name>/playbook.md`). The engine knows no department by name. Turn one off with
   `AGENT_DISABLED=cards`; its turns go to v1.
7. **Search starts before the model.** An early search of the caller's words runs beside the PII check. The model
   gets its passages if ready within 350 ms; if not, or if they don't fit, it asks `@do kb_search` with its own words.
8. **Fixed sentences where wording matters.** Refusals, the keypad prompt, card confirmations, transaction lines:
   from `catalog.json`, in three languages, PM-editable. The model phrases answers; it does not phrase compliance.
9. **Kill switches.** `AGENT_ENGINE=v1` (all of Vaani off), `AGENT_DISABLED=<department or capability>`,
   `AGENT_TOOLS=off` (KB answers only; anything else is offered to a colleague).

---

## 5. The parts: every file, old and new, and what it does

### 5.1 New: the engine (`brain/app/agent/`, 1,395 lines)

| File | Lines | What it does |
|---|---|---|
| `turn.py` | 550 | The turn: park/resume, holdings, wait for the early search, the one call, read the header, run the capability, the second call, finish (refusal, parked question, colleague offer), save call memory, the turn record |
| `protocol.py` | 114 | Reads the streamed output: header lines (`@dept`, `@lang`, `@do name {json}`, `@cannot`), then the words |
| `slots.py` | 116 | The holdings index (names, no values) and filling `{acct.1.balance}`-style slots from bank data |
| `memory.py` | 105 | Call memory: department, language, turn number, a one-line ledger per turn, the task stack (waiting for code, parked) |
| `policy.py` | 97 | Before the model: fraud, injection, small talk → v1. After the header: `decide` (answer / run / verify / v1 / refuse / handover) |
| `search.py` | 96 | The early search, its gate (≥ 3 words, not yes/no, not digits), "own data: don't wait" |
| `prompt.py` | 87 | Builds the messages: the fixed system message and this turn's user message; the second call's result text |
| `capabilities.py` | 78 | The capability registry: name, access, kind, arguments, the line the model reads |
| `departments.py` | 78 | Loads the department manifests; who owns which capability; which open questions a department guards |
| `checks.py` | 60 | The per-sentence checker (figures, slots, unsafe text) and "is this a let-me-check line" |

### 5.2 New: the departments (`brain/app/departments/`, 415 lines)

| File | What |
|---|---|
| `common.py` | `kb_search` (reuses the early search when the words are the same) and `verify` |
| `deposits/__init__.py`, `tenure.py`, `transactions.py` | Manifest; adds the rate-table chunk for the asked tenure; transactions (which account, "all", rows said by code) |
| `cards/__init__.py`, `actions.py` | Manifest (guards the card questions); `card_action` → v1's card journey; lost/stolen → fraud |
| `loans`, `digital`, `investments`, `general` | Manifests only: product questions through `kb_search` |

Playbooks in `brain/content/departments/<name>/playbook.md` (450-1,450 characters each). The core rules are in
`brain/content/prompts/agent.md` (5,748 characters).

### 5.3 Existing files changed (v1's, shared)

| File | Change |
|---|---|
| `services/conversation.py` | Hands a new request to Vaani; takes it back on `NotMine`; "prepare" starts Vaani's search and PII check during the end-of-turn wait; C-5 and C-6 |
| `services/journeys.py` | Open questions carry their own words (C-2); long "no" cancels (C-3) |
| `services/retrieval.py` | Keyword ranking by distinct words (A-1) |
| `services/kbmeta.py` | Rate-card rule (A-4) |
| `services/passages.py` | One "good enough passages" rule for both engines |
| `services/language.py` | Reply language from the caller's letters (Latin letters are never Hindi) |
| `services/guard.py`, `smalltalk.py` | Hinglish lost-card words; plain greetings |
| `adapters/bedrock.py` | The Responses route with the cache breakpoint, fallback, reasoning summary |
| `config.py`, `container.py` | Vaani settings and wiring |
| `api/conversation.py` | `GET /api/v1/agent/system-prompt` (the system message and its fingerprint) |
| `services/turns.py`, `call_metrics.py`, `audit.py` | The turn record; Vaani tokens and cache in Speed & cost |
| `content/catalog.json` | New fixed lines (`core.*` refusals, bridge, tools-off) |
| `ui/components/agent-turn.tsx` etc. | The turn view: header, decision, task stack, passages, LLM calls |
| `compose.yaml` | Ports and image as settings; shared model volumes (two stacks side by side) |

### 5.4 Not changed, still used by Vaani

Keypad verification (`auth`), the mock bank, the card journey's execution (`journeys.py`, `actions.py`), fixed
sentences (`catalog.json`, `languages/*.json`), the search models and database, the PII guard, Pipecat, the figure
check helpers (`numbers.py`), the audit log.

### 5.5 Still v1 only (not used when Vaani takes the turn)

`understanding.py` (the form and ~50 regexes), `understand.md` (10.6k characters), `answer_rules.md`, `agenda.py`,
most of `personal.py` (148 templates), `flows.py`. They run for turns Vaani hands back (section 13).

### 5.6 Tests added

| Where | What |
|---|---|
| `tests/unit/brain/test_agent.py` (407 lines) | Header reader, policy, slots, memory, prompt shape and budget, checks |
| `tests/unit/brain/departments/` | Each department's manifest; cards and deposits logic; "a new department is wired automatically" |
| `tests/unit/brain/test_bedrock_responses.py` | The Responses route, the cache breakpoint, the fallback |
| `tests/integration/brain/test_vaani_agent.py` (470 lines) | Whole turns through the API with a scripted LLM: one call, re-search, keypad, transactions, block, park/resume, both accounts, tools off, invented figures dropped |
| `research/scripts/compare_probe.py` (B2), `conversation_probe.py` | The office runs on Bedrock |

---

## 6. One turn, step by step, with exactly what is sent to the model

```
1. Caller speaks. Pipecat: Silero hears speech, keeps the first syllables, Sarvam STT streams the words.

2. The caller pauses. While Smart Turn decides "finished?" (the hold), Pipecat sends the words so far ("prepare").
   The brain starts, on those words:  - the early search (if ≥ 3 words, not yes/no, not digits, not fraud)
                                      - the PII check (masks names, numbers, etc.)
   No LLM call here.

3. Turn ends; the final words arrive (conversation.py).
   Same words as prepared → adopt the running search and PII result. Different → start them now.
   v1's fast paths first: keypad code, a bare yes/no/number to v1's open question.

4. Vaani (agent/turn.py):
   a. policy.stays_with_v1: fraud words, injection, small talk → v1. Nothing said yet.
   b. Task stack: a guarded question left open (e.g. "Shall I block…?") is parked.
   c. Verified caller → read their holdings once → an index of slot names (no values).
   d. Wait ≤ 350 ms for the early search (0 ms for "my balance / my transactions"). Keep up to 6 passages that pass
      the relevance bar, apply the source rules, add the rate-table chunk for an asked tenure.
   e. ONE streamed call:  [system message, fixed, cached] + [user message, this turn]
   f. The header arrives (~10-20 tokens): policy.decide:
        not a Vaani department / switched off → v1 (NotMine)
        no @do → answer (or refuse if @cannot)
        @do in another department's list → re-filed (traced)
        capability off / bad arguments → refuse
        lost or stolen card → v1's fraud journey
        needs a verified caller, isn't one → keypad check (v1's own step)
        else → run
   g. Words stream in; split into sentences; each checked (unsafe, figures, slots), slots filled, then sent to TTS.
   h. If a capability runs:
        kb_search: a bridge line ("Let me check…" or code's fixed one), the search (reused if same words), then a
                   SECOND call = the first call's messages + its header + the NEW passages only
        transactions: code says the rows (or asks which account). No second call.
        card_action: the model's words muted; v1's card journey asks and confirms. No second call.
   i. Finish: if nothing safe was said → refusal line + colleague offer. If a request was parked → "Now, back to your
      earlier request." + its question word for word. Save call memory (ledger line, tasks).

5. Sentences → Pipecat → Sarvam TTS → caller.
```

### 6.1 The system message (fixed; the same for every caller and turn; cached)

In this order (`prompt.static_system`):

1. **Voice style** (`answer_style.md`): persona, short spoken sentences, no lists, numbers said naturally.
2. **Core rules and format** (`agent.md`): the header format, when to `@do`, when `@cannot`, slots, "never invent a
   figure", group questions, highest/lowest only from a whole table, balances read in full, and so on.
3. **Capabilities**: one line each, with their arguments (`kb_search {query}`, `verify {}`, `transactions {account,
   count, kind, channel}`, `card_action {type, card, last4, block, reason}`, `resume`).
4. **Departments**: one line each (what they cover).
5. **Slot field names**: `acct.<n>.balance`, `txn.<n>.amount`, and so on.
6. **Every enabled department's playbook.**

Measured: **15,173 characters**, about **3,580 tokens** (Bedrock's own cached count). Fingerprint today
`3d2fd763750a`.

### 6.2 The user message (this turn only; never cached)

```
Department so far: cards. Turn 4.
Earlier turns:
  T1 deposits: "minimum balance AU Platinum" → answered
  T2 cards: "block my debit card" → security check
  ...                                              (last 12 lines; the caller's masked words, shortened; no figures)
Not finished: card_action (waiting_code)            (open tasks: names and status only)
Parked (code asks again after your answer; @do resume if the caller goes back to it): card_action
Caller details: senior citizen                      (v1's facts, if any)
The caller IS verified. Holdings:                   (or "NOT verified: you know nothing about their accounts")
  acct.1: savings, Digital, ending 4512
  card.1: debit, ending 7781 ...                    (names only; no balances)
Passages:
  [1] Rates at a glance 23 Apr 2026 › … (source, effective date)
  <the whole passage text>
  <a code note under it, if any: "the row covering 13 months is …">
  ...                                               (up to 6, plus at most 1 table chunk)
Last turns:
  Caller: … / You: …                                (last 4, word for word; masked)
Caller now: Actually, wait. What is the personal loan rate?
```

### 6.3 The second call (only after `kb_search`)

The first call's messages again (so the cached prefix grows), then:
- an assistant message: the header the model wrote and what was already said (the bridge);
- a user message: "Result of kb_search:" + the **new** passages only + "It also found N passage(s) already shown
  above…" (when some repeat) + "Now answer the caller. Header lines first (no @do this time), then the answer."

A `@cannot` in the second call → the refusal line. A `@do` that names a real capability → also refused (it can't run
anything now). A `@do` naming nothing real ("@do not") → ignored (23 Dec).

### 6.4 What the model never sees

Balances, amounts, account or card numbers, customer ids, OTP or PIN, raw bank responses, unmasked names or numbers
from the caller. Values exist only in code, which fills the slots after the checks.

---

## 7. Three worked examples (from the office logs, 23 Dec)

### 7.1 A product question answered in one call

```
Caller: What is the minimum amount to open a fixed deposit?
Early search: ready within 350 ms → 6 passages (TD KB › Term Deposit Comparison, Key Features, rate card...)
LLM call 1: in 5,186 tokens (3,582 cached), first token 574 ms, out 26 tokens
  @dept deposits
  @lang en
  The minimum amount to open a fixed deposit is ₹1,000.
Code: no @do → answer. Figure check: "1,000" is in a passage → said.
Total 764 ms.
```

### 7.2 A product question that needed a second search

```
Caller: What interest does the AU Swadesh savings account give?
LLM call 1: in 5,361 (3,582 cached), first token 524 ms:
  @dept deposits / @lang en / @do kb_search {"query": "AU Swadesh savings account interest rate"}
  Let me check the current Swadesh savings rate.          ← said now (the bridge)
Code: run kb_search (new words, so a new search; shared vector, new keywords)
LLM call 2: in 6,815 (5,359 cached), first token 544 ms:
  @dept deposits / @lang en
  AU Swadesh Savings Account offers interest of up to 6.75% p.a. on savings balances, with monthly interest payouts.
Total 1,293 ms. (Before A-4, the rate-card rule hid the guide and both engines refused.)
```

### 7.3 A card block, a topic switch in the middle, then "no"

```
T1 Caller: What is the minimum balance for the AU Platinum savings account?   → ₹25K (one call + search)
T2 Caller: Please block my debit card
   @dept cards / @do card_action {"type":"block","card":"debit",...}
   policy: card_action needs a verified caller → keypad check; task "card_action waiting_code" saved
T2+code: keypad code entered (keypad only; never through STT or the LLM)
   model: @do card_action again → run → v1's card journey: "temporarily or permanently?"   (C-4 fixed this step)
   "Temporarily" → v1 code: "Which card: ending 7781 or 3390?" → "7781" → "Shall I go ahead?" (open, guarded)
T3 Caller: Actually, wait. I want to take a personal loan. What is the interest rate?
   Task stack: the confirmation is parked (its own words kept)
   @dept loans / @do kb_search → "Personal loan interest rates are up to 30% p.a. Processing charges are up to 4%…"
   Code: "Now, back to your earlier request. Just to confirm, I'll temporarily block your debit card ending 7781.
          You can unblock it any time. Shall I go ahead?"                (re-opened, fresh timer)
T4 Caller: No, leave the card as it is → v1 code: "No problem, I won't." Nothing changed.
```

---

## 8. The prompt: sizes, caching, and "are we overloading the context?"

### 8.1 Measured sizes (office, 23 Dec)

| What | Tokens in | Of which cached | Tokens out |
|---|---|---|---|
| System message alone | ~3,580 | all, from the 2nd request on a warm server | — |
| First call, no passages (e.g. "my balance", before verification) | 3,598-3,691 | 3,582 | 21-84 |
| First call with passages | 4,570-5,697 | 3,582 | 17-166 |
| Second call (after kb_search) | 4,374-6,815 | the whole first call (4,149-5,359) | 17-48 |
| First call right after a brain restart | 3,633-4,729 | **0** (the cache is cold for a moment) | |

v1 for comparison: the understanding prompt alone is 10.6k characters (~2.5k tokens) plus the answer call's prompt and
passages, **in two calls in a row**.

### 8.2 Are we overloading the context?

**No.** About 3.6k-6.8k tokens per call is small. The model reads far larger contexts, and a voice turn needs nothing
like that. The real question is not "does it fit" but "does every part earn its place", because:

| Effect of a bigger prompt | Size of the effect for us |
|---|---|
| Cost | Cached tokens cost a tenth ($0.022 vs $0.22 per million). The uncached part (passages, history) is what costs |
| Speed (time to read the prompt before the first token) | Small at this size: the route test found no speed gain from caching at ~3,400 tokens. Measured first-token time is 0.4-1.1 s whatever the size |
| Attention ("lost in the middle") | **This is the one that bit us**: when the same passages were shown twice (A-7), the model gave up. Not a size problem, a clutter problem. Fixed |
| Wrong department's rules leaking into an answer | Not seen in any run. All six playbooks are ~1,000 tokens |

### 8.3 When does size make a difference?

- **The passages** are the biggest and most variable part (a rate card chunk is long; up to ~2,000 tokens). They are
  uncached. They are where clutter or repeats hurt accuracy.
- **History**: the last 4 turns word for word + 12 ledger lines. Grows to a few hundred tokens, then stays flat.
- **The system message** grows with every rule and department. A test fails if it passes ~6,000 tokens
  (`test_the_system_message_stays_within_its_budget`). It went from ~3,100 (21 Dec) to ~3,580 (23 Dec) with the new
  rules. At ~6,000, or when cached turns get slower, or when one department's rules leak into another's answers, we
  send only the current department's playbook (ADR 0006, "two-tier"). Today it is not needed: every playbook in one
  cached block makes a topic switch free (no second call to load the new rules).

---

## 9. The search (RAG) in depth

### 9.1 How documents become searchable (ingest)

1. **Parse** each KB file (DOCX, PDF, XLSX) into blocks: headings, paragraphs, tables (`parsers.py`).
2. **Chunk** them (`chunking.py`): a chunk stays inside one section, and each chunk carries its **product path**, e.g.
   `CASA+TD KB › AU Swadesh Savings Account › High Interest Earnings`. Product titles are found by the prefix "AU ".
   A long table is split into parts of a few rows each (this is what split the FD table into 4 chunks).
3. **Embed** each chunk with **bge-m3** (a multilingual model; Hindi and English land in the same space), on
   `section path + text`, stored in Postgres with **pgvector**.
4. **Full-text index**: Postgres `tsvector` (English) on `section path + text`.
5. **Metadata**: document type (guide, FAQ, rate card), effective and expiry dates, version (`kbmeta.py`).

Real KB at the office: 5 files, 213 chunks.

### 9.2 How a question is searched (the same for v1 and Vaani)

```
question ──► bge-m3 vector ──► 30 closest chunks by meaning (pgvector)
         └─► keywords ───────► 30 chunks by full text, ranked by distinct question words matched, then ts_rank_cd
         RRF fusion: each chunk scores 1/(60 + rank) in each list; high in both = first
         Reranker? With a GPU: a cross-encoder reads question + chunk together and re-orders (strongest).
                   On CPU (office, EKS UAT): no reranker; the RRF score is scaled 0..1
         Cut: the top 6, if the closest by meaning is close enough (else "low relevance": none)
         Source rules (kbmeta.select_sources): drop expired / not yet effective; a rate question prefers the rate
                   card only when the card states the named product's rate; dedupe
         Department note (deposits): add the one rate-table chunk whose row covers the asked tenure
```

**Vaani's additions:** the search starts early (section 6, step 2) and runs once per turn. If the model asks
`kb_search` with exactly the caller's words, the early result is reused; with other words, the vector is reused and the
keywords are the model's (usually English: this helps Hindi questions, whose Devanagari words never match the English
full-text index). On the second call only new chunks are shown.

**v1 for comparison:** the same search, but started **after** the understanding call, with the English query that
call wrote, and with a 3 s timeout that often left keywords only (S1). The search fixes A-1 and A-4 are in shared code,
so v1 got them too.

### 9.3 Why it failed, and why it works now

| Question | Why it failed | What changed | Now |
|---|---|---|---|
| Any, on the office laptop (Dec 19-20) | Meaning search timed out (threads stall, memory trimmed, two brains) → keywords only | S-1, S-2, S-3 | Embedding ~0.2-0.4 s; slow-embedding warnings rare |
| Gold-loan processing fee | Keyword ranking rewarded repeats | A-1 | Fee table 1st (was 7th, cut) |
| 2-year senior FD | Table split in 4; the right part ranked 5th; 3 reached the model | A-2 (add the row's chunk) | 7.50%, every run |
| Highest senior FD | Only the last part of the table seen | A-5 (prompt rule) | 7.75% in the last two runs; proper fix open |
| Swadesh savings rate | Rate-card rule hid the guide | A-4 | 6.75% |
| Lounge access | Group vs member | A-3 | Answers naming cards |
| Re-search refusals | Same chunks shown twice | A-7 | Fixed 23 Dec, offline-tested |

### 9.4 Measured search quality (no LLM; 79 golden questions that name their source + 5 office questions; CPU)

| | Before A-1 | After A-1 |
|---|---|---|
| Right chunk 1st | 51.9% | **65.8%** |
| Right chunk in top 3 | 77.2% | **84.8%** |
| Right chunk in top 6 (what the model gets) | 92.4% | 92.4% |
| MRR | 0.676 | **0.769** |
| Keyword search alone, top 6 | 70.9% | **91.1%** |

### 9.5 Is our search poor?

**It is decent for a CPU-only setup, not perfect.** About 92% of the time the right chunk is in what the model reads.
The failures we saw were not "search is broken" but specific, fixable things: one ranking formula, one source rule,
tables split across chunks, and slowness on the office laptop. What is still weak:

| Weakness | Effect | Fix later |
|---|---|---|
| No reranker on CPU | ~8% of questions miss the right chunk in the top 6 | A GPU, or a small CPU reranker (to measure) |
| Tables split into parts | "Highest / lowest / compare" questions see part of a table | Keep each table whole, or fetch neighbouring parts (needs re-chunking and a re-index; measure with `python -m tests run retrieval`) |
| English-only full-text index | Hindi words never match by keywords; meaning search carries Hindi alone | The model's `kb_search` query in English; or a Hindi-aware index |
| Bigger KB | More chunks repeating common words; A-1 reduces the worst of it | The reranker |
| Two sources disagree (gold-loan fee "up to ₹750" vs rate card "up to 1%") | The model may hesitate or pick one | A content fix by the bank; noted, not handled |

---

## 10. Every test we ran, in order, with the results and what we did next

| Date | Run | Engine | Result | What it told us → what we did |
|---|---|---|---|---|
| 19 Dec | L1, 8 questions | v1 | turns 5.9-8.2 s, first 26 s | Bedrock spike; 4-6 s outside the LLM → S1 |
| 20 Dec | S1, stage probe | v1 | search 3 s = timeout, all in series | → threads fix, design of the early search and one call |
| 20 Dec | B1a, smoke pack | v1 | 22/24, P50 3.5 s | two-requests-in-one-turn and a figure-check refusal: both targets of the new design |
| 20 Dec | S4 (free), A1 (5 calls) | Vaani | Luna writes the header format | → departments built |
| 21 Dec | A1 departments | Vaani | 7/7 | right departments picked |
| 21 Dec | A2, 8-turn call | Vaani | 5 problems | cache 0; "Hello" LLM; offer repeated; 2-year FD refused; side question → S-6, S-7, C-6, A-2 |
| 22 Dec | A2 v2 | Vaani | 3 problems | cache works from turn 3; FD refused again; lounge; "please block" taken as yes → A-2, A-3, C-5 |
| 22 Dec | R1 route test | both routes | 13/14 each; 944 vs 988 ms | Responses kept (cheaper, same speed) |
| 22 Dec | A2 v3 | Vaani | 10/11 | gold-loan fee refused → A-1 (reproduced locally with the real KB) |
| 22 Dec | A2 v3 again | Vaani | 10/11 | "first or second one?" → A-10 |
| 22 Dec | A2 v4 | Vaani | **11/11** | slow first tokens (Bedrock) |
| 22 Dec | B2 | Vaani | **12/15**, 1,028 / 1,079 ms | Swadesh, highest FD, transactions... → A-4, A-5, A-11, A-12 |
| 22 Dec | B2 | v1 | **11/15**, 1,323 / 1,888 ms | the bar to beat |
| 22 Dec | Conversation script | Vaani | **10/18** | topic switch lost the block (C-2), long "no" (C-3), probe faults |
| 22 Dec | Tools off | Vaani | 4/4 | KB-only mode works |
| 23 Dec | B2 (by mistake on old code) | Vaani | 8/15 | every turn that searched again failed → variance on the re-search path (A-7) |
| 23 Dec | B2 | Vaani | **13/15**, 865 / 922 ms | → C-4, A-6, transactions by code |
| 23 Dec | Conversation script | Vaani | **14/18** | |
| 23 Dec | Conversation script | Vaani | **17/18** | C1 passes end to end |
| 23 Dec | B2 | Vaani | **14/15**, 804 / 841 ms | → A-7, A-8, probe fix (offline-tested only) |

Offline tests: Vaani integration 27 and unit 307 pass at `adb920a`. The full offline suite (~800 tests) last ran
complete on 22 Dec; since then only unit + Vaani tests (the owner paused full runs).

**Read these numbers with care.** B2 has 15 questions and the conversation script 18 checks. One item is ~7%. The
same code gave 12/15 and 8/15 on different runs, because of the re-search path (now fixed). These runs show direction,
not statistics. The bigger packs (smoke, regression, golden) are the next level of proof.

**What the latency numbers are and aren't.** They are text turns through the API: from the words arriving to the
first sentence ready. A voice call adds speech-to-text finishing, turn-taking (Smart Turn) and text-to-speech's first
audio. Live voice through Vaani is **not measured yet**.

---

## 11. What we researched, what we adopted, what we rejected

| Question | What we found | Decision |
|---|---|---|
| Multi-agent (orchestrator → specialists) or one agent? | LiveKit, OpenAI Agents SDK, ElevenLabs, Pipecat Flows swap instructions per agent; a handoff is a new LLM call. LiveKit's own advice: one agent with tools until a step needs different instructions or access. τ-bench (ICLR 2025): agents under 50% task success, so policy belongs in code | **Scoped single agent**: one call, departments as packages, policy in code (ADR 0006) |
| One department's rules per turn ("one hat") or all? | All six playbooks ≈ 1,000 tokens, cached; a switch costs nothing | All for now; split at a measured trigger (8.3) |
| Header lines or one JSON object? | Code can decide after ~15 tokens; words stream as plain text; the same on Bedrock and the test LLM; native tool calls usually end the reply, forcing a second call | **Header lines**, JSON only for `@do` arguments |
| Is the prompt cached on Bedrock? | Bedrock docs + Luna model card: automatic mode only reuses a whole earlier request; explicit breakpoints are Responses-only. Measured 0 cached | **Responses API** with a breakpoint, Converse fallback |
| OpenAI SDK for the Responses route? | Wouldn't remove AWS request signing (needed with an IAM role on EKS) or Bedrock's cache fields; its retries would fight our hedging | Rejected |
| Why did keyword search lose the gold-loan table? | `ts_rank_cd` scores repeats and closeness, not rarity | Distinct-words-first ranking (no new library, no re-index) |
| Reranker on CPU? | The strongest ranking fix, but needs a GPU for speed | Not on UAT; revisit |
| Search only when the model asks? | Then every product question pays a second LLM call (~1-2 s) | Code starts the search early; the model can still ask |

---

## 12. Do we rely too much on the LLM? Hallucination risk, honestly

### 12.1 What the LLM decides, and what it doesn't

| The LLM decides | Code decides |
|---|---|
| Which department (code checks it exists, is on, owns the capability; re-files if not) | Fraud and risk (word lists before the model; `hands_over` after) |
| Whether to search again, and with which words | Whether the caller is verified; whether the capability is allowed |
| The wording of a product answer, from the passages | Every own-data figure (slots), every bank change (journeys), every confirmation and refusal sentence |
| The wording around slots ("Your account ending {acct.1.last4} has {acct.1.balance}") | Which account, which card, temporary or permanent, the yes, the audit |
| `@cannot` when the passages don't answer | Reply language (from the caller's letters) |

That is **more** reliance on the LLM than v1 had for understanding (v1's form was corrected by 50 regexes), and **the
same** for answers (v1's answer call also phrased KB answers). The gain: fewer moving parts, one call, and questions
v1's closed list of 37 details could not even take.

### 12.2 The guards against invented content

1. **Figure check, sentence by sentence**: every number must appear in a passage, the caller's data or their words.
   Otherwise the sentence is dropped, never said. Tested: "The bonus rate is 9.99%" with no source is never said.
2. **Slots**: the model cannot write a balance; it can only name a slot, and code fills the real value.
3. **`@cannot` → a fixed refusal** with a colleague offer, not a guess.
4. **Actions are code's**: the model can ask for a block; it cannot do one or confirm one.
5. **Bridge lines that promise nothing are dropped** (A-8).

### 12.3 What can still go wrong

| Risk | Example we saw | Status |
|---|---|---|
| A real number from the wrong row or product | "Highest FD 7.50%" (a real number in the passages, but not the highest) | The figure check can't catch this: the number has a source. Rule A-5 + whole tables later |
| A claim with no number | "Savings balance par alag extra rate nahi" (no extra rate on savings): true here, but not figure-checked | Only the prompt and tests guard non-numeric claims |
| A vague answer instead of the answer | Minimum balance: "depends on the variant" without examples | Accepted when it is a fair clarification; tracked in B2 |
| Run-to-run variance | 12/15, 8/15, 13/15, 14/15 | Larger packs (smoke, regression) before UAT |
| Wrong department | Not seen in A1, A2, B2 | Code re-files when the capability says otherwise |

**So:** the hard rules (figures, permissions, bank changes) are enforced by code and cannot be broken by the model.
The soft parts (picking the right passage, the right row, the right emphasis) depend on the model and the search, and
are what the tests measure. That is the right split for a bank: the model can be unhelpful, but it cannot move money,
change a card or invent a figure.

---

## 13. catalog.json and the old code: is the revamp done?

### 13.1 Why catalog.json is still big, and should stay

`brain/content/catalog.json` is 108 KB with ~313 fixed sentences (each in English, Hindi and Hinglish). It is **not
dead code**. Vaani uses it for everything that must be said exactly:

| Used by Vaani | Examples |
|---|---|
| Refusals and offers | `core.refuse`, `core.unavailable`, `core.tools_off`, the colleague offer |
| The keypad prompt | "For your security, I need to verify it's you. I've sent an OTP…" |
| The card journey | "temporarily or permanently?", "Which card is it…", "Just to confirm, I'll…", "No problem, I won't." |
| Transactions and "which account?" | `txn_intro`, `txn_merged_intro`, the per-row lines |
| Bridge and resume | "One moment, let me check that.", "Now, back to your earlier request." |

Fixed sentences are a **feature** in a bank: compliance-reviewed wording, the PM edits them on `/journeys` without
code, and they cost no LLM time. Vaani moved **free-form answers** to the model; it did not and should not move
**compliance wording** to the model.

### 13.2 What is still v1, and what that costs

| Still on v1 | What happens on such a turn | Cost |
|---|---|---|
| Fraud and risk (lost card, unknown payment, shared OTP) | Caught by code words **before** the model → v1's fraud journey | No extra call (good) |
| Small talk, injection | Code, before the model | None |
| Complaints, payments, sales leads, priority banking, handover | Vaani's call names a non-Vaani department → `NotMine` → v1 runs its understanding call and its flow | **One wasted Vaani call** + v1's calls on these turns |
| The keypad code, the "yes" to a confirmation | v1's code | None (no LLM) |
| Everything when `AGENT_ENGINE=v1` | v1 | The fallback |

### 13.3 What is old and can go later

`understanding.py` (798 lines, ~50 regexes), `understand.md`, `answer_rules.md`, `agenda.py`, most of
`personal.py`'s 148 templates, `flows.py`. They can be removed only when every department above has moved to Vaani,
and v1 is no longer the fallback. Until then they are the safety net.

### 13.4 So, did we make good changes, or is a lot left?

| Part | Status |
|---|---|
| The conversation core for 6 departments | **Done**: one call, policy in code, slots, checks, task stack |
| Speed | **Much better** on text turns (median first words ~0.8-1.0 s vs ~1.3 s; whole reply ~0.85 vs ~1.9 s); voice not measured |
| Accuracy on the B2 set | **Better** (14/15 vs 11/15), with variance |
| Search | **Better** (A-1, A-2, A-4); whole tables and a reranker still open |
| Departments still on v1 | **Left**: complaints, payments, sales, priority, handover, fraud (fraud can stay in code) |
| Own data beyond balances and transactions | **Left**: loans, credit-card dues, FD details |
| Retiring v1's understanding path | **Left**: after the departments move |
| Barge-in ("what was heard"), ZDR check on Bedrock, a general task stack | **Left** |

Roughly: the hard, risky part (a new core that is faster and at least as accurate, with the same guarantees) is done
and measured on small sets. The remaining work is moving the rest of the departments over and then deleting the old
path. That is wide, not deep.

---

## 14. What is still open

1. **Confirm today's two fixes on Bedrock** (the re-search and the empty Hindi reply): one run of B2 and the
   conversation script after the merge.
2. **Merge `vaani` into `main`**; then make `vaani` the default engine (today the code default is `v1`).
3. **Live voice calls through Vaani** (Pipecat, Sarvam): latency and accuracy with speech.
4. **The bigger packs on Bedrock**: smoke, regression, golden (more questions, less noise than B2).
5. **Whole rate tables** (re-chunking + re-index, measured with the retrieval suite) → fixes "highest / lowest /
   compare" properly.
6. **Move departments**: complaints and payments next; then sales, priority, handover.
7. **PM decisions**: the FD default (domestic, callable, under ₹3 crore); the gold-loan fee conflict between the two
   documents.
8. **Before UAT**: ZDR (data retention) on Bedrock with AU's AWS admin; Vaani's numbers on EKS's own CPU.
