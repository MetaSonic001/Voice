# How it works: v1, the plan, and Vaani as built

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0006).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

> **Since 23 Dec (ADR 0006):** every department is on the agent, including fraud, payments, complaints, sales and a
> transfer to a person. Where this document says a turn "goes to v1", or that fraud words are caught before the model, or
> that only card questions are "guarded", read ADR 0006 instead.

Updated 21 Dec 2026. First written 20 Dec for the tech team's questions, as a **target** design. It now covers three
things side by side:

| Name | What it is | Where |
|---|---|---|
| **v1** | The engine that runs today: two LLM calls on most turns, templates and journeys in code | `main` branch, `brain/app/services/` |
| **The plan (20 Dec)** | The target design written for the tech team (§3, §9) | This document, first version |
| **Vaani (built)** | The new engine: one LLM call per turn, departments as packages, code-owned policy | `vaani` branch, `brain/app/agent/` and `brain/app/departments/`; ADR 0006 |

Vaani is switched on with `AGENT_ENGINE=vaani`. With `AGENT_ENGINE=v1`, nothing of it runs (the kill switch). Even
with Vaani on, v1 still handles everything Vaani does not own (§2.2), so v1 is not removed: it is the fallback and
the owner of the risky flows.

**Short answer to "what is it?"**: a **scoped single agent**. One LLM call per turn, which can work as any of six
departments. Each department is built, tested and switched on or off like a specialist, but it is not a separate LLM
hop. Code decides what is allowed; the model only understands and phrases. §5 explains why it is this and not a
multi-agent design.

Contents:
1. One turn in v1
2. One turn in Vaani, as built (the full flow)
3. v1 vs the plan vs what is built, part by part
4. Departments: what one is, and how to add one
5. Multi-agent vs scoped single agent (and the "one hat at a time" proposal)
6. The prompt: what goes in, measured sizes, caching, and when to split it
7. The review of 21 Dec: four issues, before and after
8. What is still skipped, and why
9. The tech team's first questions (20 Dec), with what was built
10. The Vaani folder (git worktree)

---

## 1. One turn in v1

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
| Built first on the LLM's free model, which misread often | Code regexes were added to fix its readings |
| Fear of invented figures in a bank | Every own-data reply became a template; the LLM was kept away from data |
| Fixing each bad call where it happened | Phrase-level rules piled up (incident-dated comments in 5 files) |
| The PM editor (ADR 0011) | A third way of replying (flows) next to templates and the LLM |

Each step was reasonable alone. Together they give three reply engines, a closed list of 37 own-data details (a
question outside it cannot be answered), and two LLM calls in a row on most product questions.

---

## 2. One turn in Vaani, as built

### 2.1 The flow, step by step

```
Caller speaks
  │
  ▼
Pipecat (unchanged): Silero hears speech, pre-roll keeps the first syllables, Sarvam STT streams the words
  │
  │  The caller pauses. If the words are in but the turn is held open (Smart Turn says "not finished", or the
  │  silence timeout is still running: the "hold"):
  │    Pipecat sends the words so far to the brain ("prepare")             ← NEW 21 Dec (§7, issue 2)
  │    the brain starts, on those words:
  │       - the early search (embedding + pgvector + full-text), if the words could be a product question
  │       - the PII check (masking names, numbers, etc.)
  │    no LLM call here (v1 made one; Vaani doesn't need it)
  │
  ▼  End of turn. The final words arrive.
conversation.py (v1's entry point, shared)
  0. Same words as prepared? → adopt the search and the PII result already running. Different? → start them now.
  1. v1 fast paths in code: keypad code, a bare yes/no/number to v1's open question → v1 answers, no LLM
  2. Open question the caller left?
       - a colleague offer, or a question a Vaani department guards (cards: "Shall I block…?") → Vaani takes it
       - any other v1 question → v1 takes it
  │
  ▼
agent/turn.py (Vaani)
  3. Before the model, in code (policy.stays_with_v1): fraud and risk words ("card kho gaya", "OTP share kiya"),
     instruction-injection attempts, small talk → handed back to v1 (NotMine). Nothing has been said yet.
  4. Task stack: if the caller left a guarded question with a side question, park it (§7, issue 3)
  5. Verified caller? → read their holdings once (an index of slot names, no values)
  6. Wait up to 350 ms for the early search (0 ms if the question is about their own balance or transactions)
  7. ONE streamed LLM call:
        system message (the same for every caller; cached through the Responses API, §6.2): persona, rules, format, department list,
                       capability list, every enabled department's playbook
        user message (this turn): call memory, verified or not, holdings index, passages, last 4 turns, the words
     The answer starts with a short text header, then the words:
        @dept cards            which department this is
        @lang hinglish         reply language (code has the last word: Latin letters are never Hindi)
        @do card_action {...}  a capability and its arguments (optional)
        @cannot                "the passages don't answer this" (optional)
        Your card…             the words to say, with slots like {acct.1.balance} for the caller's own figures
  │
  ▼  The header is read as soon as it arrives, before any word is spoken:
  8. policy.decide (code):
       department not Vaani's or switched off           → v1 takes the turn (NotMine)
       no capability                                    → answer (or refuse if @cannot)
       capability in another department's list          → re-filed to that department (traced)
       capability switched off / arguments unreadable   → refuse
       capability says "this belongs to v1"             → v1 (cards: a block because the card is lost → fraud)
       needs a verified caller and the caller isn't     → keypad security check first
       otherwise                                         → run
  9. Words, sentence by sentence, each one checked before it is said:
       unsafe output, the figure check (every number must be in a passage or the caller's data), slot names valid;
       code fills each slot from the bank data. A sentence that fails is dropped, never "fixed".
 10. If a capability runs:
       read (transactions, kb_search): "One moment, let me check that." if nothing was said yet; then the
         capability; then a SECOND, smaller LLM call that reuses the cached prefix and adds the result.
       action (card_action): the model's words are muted. Code runs v1's card journey: which card? temporary or
         permanent? then the fixed confirmation line. The caller's "yes" next turn is read by v1's code, which
         blocks the card (idempotency key), reads it back, writes the audit event and says the reference.
         No second LLM call.
 11. Finish: refusal line if nothing safe was said ("I'm sorry, I don't have the details on that one…"), and a
     colleague offer; or, if a request was parked, "Now, back to your earlier request." + its question again.
 12. Call memory saved: department, language, one ledger line for this turn, open tasks, parked requests.
  │
  ▼
Sentences go to Pipecat one by one → Sarvam TTS → the caller
```

### 2.2 Who owns what

| Owned by Vaani (one LLM call) | Owned by v1 (unchanged code paths) |
|---|---|
| Product questions for deposits, cards, loans, digital banking, investments, general | Fraud and risk: lost or stolen card, unknown payment, shared OTP/PIN (fraud first, in code) |
| The caller's own balance and transactions (deposits) | Complaints, payments, sales leads, priority banking, handover to people |
| Card block, unblock and channel controls (v1's card journey does the change) | The keypad code itself, the "yes" to an action's confirmation |
| Asking for the keypad security check when own data is needed | Small talk, injection attempts |
| Parking and resuming a guarded question (task stack) | Every turn when `AGENT_ENGINE=v1` |

### 2.3 What decides, in one table

| Decision | Made by | Why not the model |
|---|---|---|
| Is this fraud or risk? | Code word lists before the model; a capability's `hands_over` after it | A missed fraud call is the worst outcome; code is predictable and tested |
| Which department? | The model writes `@dept`; code checks it exists, is on, and owns the capability (else re-files) | The model is good at reading Hinglish; code keeps it inside the rules |
| Is the caller allowed this? | Code (`policy.decide`): verified, capability switched on | Permissions never depend on wording |
| Which card, block type, confirmation | Code (v1's card journey) | A bank change needs exact, auditable steps |
| The figures said | Code fills slots; the figure check drops any number with no source | Answers never invent figures |
| Reply language | Code (from the caller's letters), the model breaks ties | The test LLM once answered a Roman-letter question in Devanagari |
| Wording of the answer | The model | This is what it is good at |

---

### 2.4 Why the model writes header lines, not one JSON object

The model's output starts with a few lines (`@dept`, `@lang`, `@do <capability> {json arguments}`, `@cannot`), then
the words to say. The arguments are JSON; the envelope is not. Why:

| | Header lines + plain words (Vaani) | Everything in one JSON object |
|---|---|---|
| When code can decide | after the header, ~10-20 tokens in: the department, policy and access are checked before a word is said | after the whole object closes, or with a partial-JSON parser |
| Speaking while it streams | the words are plain text: split into sentences, each checked (figures, slots) and spoken as it arrives | the words are inside a JSON string: escapes (quotes, newlines, ₹) must be undone while streaming |
| Provider | the same text on Bedrock and the test LLM | strict JSON schemas and tool calls differ per provider; a native tool call usually ends the reply, so the answer needs a second call |
| Structure where it matters | the `@do` arguments are JSON, parsed and checked by code; unreadable arguments are refused (`bad_args`) | the provider can enforce the schema for the whole object (strict mode) |
| Tokens | a little fewer (no keys, braces or escapes around the answer) | a little more; not the deciding reason |
| Risk | the model can write a bad header: code then refuses or hands to v1; no format error seen in the office runs | invalid JSON is rarer with strict mode |

v1 uses strict JSON for its understanding call, and that is why its first word waits for a whole round trip; the
header is what lets Vaani speak from the same call. If a model ever writes bad headers often, the fallback is strict
JSON with the answer streamed from one field, not a change of design.

## 3. v1 vs the plan vs what is built, part by part

| Part | v1 | The plan (20 Dec) | Built in Vaani (21 Dec) |
|---|---|---|---|
| LLM calls on a product question | 2 in a row (understanding, then answer) | 1 | **1** (2 only after a read capability ran) |
| Understanding | 57-line form, 37 detail values, 50 regex fixes | A capability + arguments, no form | **Built**: the 4-line header (`@dept`, `@lang`, `@do`, `@cannot`) |
| Departments | One "department" field in the form | Department scopes with their own rules | **Built** as packages (ADR 0006): 6 departments, each a folder of code + a playbook |
| Department rules in the prompt | — | Only the current department's block, cached per department | **All** enabled playbooks in one cached block (§6 says why, and when to change) |
| Early work while the caller pauses | v1's understanding LLM call | Early understanding + early search | **Early search + PII check**; no LLM call (§7, issue 2) |
| Search gate | — | Code decides when to search early | **Built**: ≥ 3 words, not yes/no, not keypad; no wait for own-data questions |
| Own-data answers | 148 templates | LLM words + slots; code fills values | **Built** for balances and transactions (deposits) |
| Actions | journeys.py, flows.py | A registry of ~12 capabilities | **4 capabilities** (`kb_search`, `verify`, `transactions`, `card_action`); the action reuses v1's tested card journey |
| Policy | Spread over routing code | One module before every capability | **Built**: `agent/policy.py` |
| Several requests, topic switch | agenda.py + pending holders | A general task stack owned by code | **Built for guarded questions only**: park and resume (§7, issue 3); v1's agenda still handles the rest |
| Call memory | facts + last 6 turns | + a ledger line per turn | **Built**: `AgentMemory` (department, language, ledger, tasks) + v1's facts + last 4 turns |
| Bridge line while a capability runs | Opener from call 1 | Written by the model | **Fixed line** "One moment, let me check that." when the model said nothing; the model's own bridge when it did |
| Figure check | KB answers | + slots + action status | **Built** sentence by sentence |
| Kill switch | None | Agent off → handover | **Built**: `AGENT_ENGINE=v1`, `AGENT_DISABLED` per department or capability, `AGENT_TOOLS=off` (KB answers only, every other request offered to a colleague) |
| Cost and cache in metrics | v1's two calls | — | **Built 21 Dec**: Speed & cost now counts Vaani's calls (before, they showed as zero) |
| Structured rate table | — | New | **Not built** (§8) |
| ZDR check on Bedrock | — | Startup check | **Not built** (§8) |
| Barge-in: only what was heard | Interrupted turns stored | Report which sentence was playing | **Not built** (§8) |

---

## 4. Departments: what one is, and how to add one

### 4.1 Before and after

| | Before (1194dd2–3264791) | Now (ADR 0006, 21 Dec) |
|---|---|---|
| Department names | `products`, `accounts`, `general`: made up, not the bank's | The bank's own, from `research/domain-map.md`: deposits, cards, loans, digital, investments, general |
| Where the code lives | `app/capabilities/` (one flat folder) | `app/departments/<name>/` (one package each) + `app/departments/common.py` (shared) |
| Where the rules live | `content/prompts/dept_products.md` etc. | `content/departments/<name>/playbook.md` |
| What the engine knows | Hard-coded department names | **Nothing about any department**: it reads the manifests |
| Card actions | v1 only (second LLM call) | `card_action` in the cards department (one call) |
| Turning one off | — | `AGENT_DISABLED=cards` (its turns go to v1) |

Text and code are in two folders mirrored by name, not one folder, because the PM edits and releases text on
`/journeys` (ADR 0011), while code goes through review and deployment.

### 4.2 A department's manifest

```python
register(Department(
    name="cards",
    about="debit and credit cards: variants, fees, …; blocking, unblocking and switching channels (with the caller's yes)",
    capabilities=("kb_search", "verify", "card_action"),   # what the model may ask for in this department
    team="debit_cards",                                     # who the colleague offer goes to
    passage_note=None,                                      # optional: a note from code under a passage
    guarded=("action", "action_target", "block_type"),      # open questions parked, not lost, on a side question
))
```

A capability (in `agent/capabilities.py`) has: a name, who may use it (`public` or `verified`), one line the model
reads, its arguments, the function that runs it, its kind (`read` or `action`), and optionally `hands_over`: a check
on its arguments that sends the request to v1 (cards: a block because the card is lost goes to fraud).

### 4.3 Today's departments

| Department | Capabilities | Special |
|---|---|---|
| deposits | kb_search, verify, transactions | Picks the rate-table row for the tenure asked, in code |
| cards | kb_search, verify, card_action | Block, unblock, controls; lost → fraud; guarded confirmation |
| loans | kb_search, verify | Product questions; own loan data later |
| digital | kb_search | App, net banking, UPI questions |
| investments | kb_search | No advice (playbook rule) |
| general | kb_search | A security check asked here is re-filed to deposits |

Still on v1: fraud, complaints, payments, sales, priority, handover.

### 4.4 Adding a department

1. `brain/app/departments/<name>/__init__.py`: the manifest (and its own capabilities, if any).
2. `brain/content/departments/<name>/playbook.md`: its rules, in plain words.
3. Add the name in `app/departments/__init__.py`.
4. Its tests in `tests/unit/brain/departments/`. The shared tests (`test_departments.py`) check it automatically:
   manifest complete, playbook present, capabilities exist, prompt includes it once, switching it off removes it,
   and the prompt stays under its size budget (§6).

The engine, the policy and the prompt builder do not change.

---

## 5. Multi-agent vs scoped single agent

### 5.1 The two shapes

| | Orchestrator → specialist agents | Scoped single agent (Vaani) |
|---|---|---|
| Specialisation | Each specialist: own prompt, tools, rules | Each department: own playbook, capabilities, team, tests |
| LLM calls per normal turn | **2**: orchestrator picks, specialist answers | **1**: the call already has every department's rules |
| Switching department mid-call | The orchestrator picks another (same 2 calls) | Free: the next sentence is already in scope |
| Shared state on a switch | Passed between agents | One call memory, always there |
| Latency at our Bedrock numbers | 2 × ~0.4–1 s to first token, every turn | 1 × ~0.4–1 s on most turns |

v1 already **is** the two-call design (understanding = orchestrator, answer/templates = specialist). Going to an
orchestrator + specialists would keep v1's latency.

### 5.2 The "one department hat at a time" proposal (shared on 21 Dec)

The proposal: a scoped single agent that wears one department "hat" at a time. Block 1 of the prompt (persona,
rules, department list) is always there; Block 2 is the current department's rules, swapped by code in `state.py`
and `turn.py` when the topic changes.

| | The proposal | Vaani as built | Which is better now |
|---|---|---|---|
| Calls per turn | 1 | 1 | Same |
| Department rules in the prompt | Only the current one (Block 2 swapped) | All enabled ones | Vaani: no switch cost (§6) |
| Who picks the department | The model, then code swaps Block 2 | The model writes `@dept`; code checks and re-files | Vaani: code can correct a wrong pick |
| Folders | Not specified | Code and text mirrored per department | Vaani |
| Actions | Model calls a tool | Code's journey asks, confirms, executes, audits | Vaani |
| Task stack | Yes, general | Guarded questions only (park and resume) | Proposal is wider; ours covers the risky case (§7) |
| Per-department fixed lines | Yes | Shared fixed lines (`core.*`, `card.*`) | Proposal; not needed yet (§8) |
| Departments | ~10 | 6 (+ 6 on v1) | Proposal is wider; ours grows by folder |

So the proposal and Vaani are the same family. Vaani differs on purpose in one place: it keeps every playbook in the
prompt while they fit (§6).

### 5.3 What production systems do

LiveKit Agents, the OpenAI Agents SDK, ElevenLabs workflows and Pipecat Flows all swap instructions per agent or
node. A handoff is a tool call that returns a new agent, which then makes its own LLM call. They do this because their
agents' instructions are large or owned by different teams. LiveKit's own advice: start with one agent and tools; a
handoff is worth it when a step needs different instructions, tools or access rules. Our playbooks are small (§6), so
we are on the "one agent" side of that line for now.

Sources: [LiveKit agents and handoffs](https://docs.livekit.io/agents/logic-structure/agents-handoffs/),
[LiveKit handoff pattern](https://livekit.com/blog/handoff-pattern-voice-agents). Also Decagon AOPs (procedures loaded
per task), ElevenLabs "selective specialization", τ-bench (Yao et al., ICLR 2025: agents under 50% task success,
pass^8 under 25%, which is why policy stays in code).

---

## 6. The prompt: what goes in, sizes, caching, and when to split it

### 6.1 What is sent on every call

**System message**: the same for every caller and every turn, so Bedrock caches it. Measured 21 Dec (tokens
estimated at 4.4 characters each, calibrated on the LLM's cached count of 3,072):

| Piece | File | Tokens |
|---|---|---|
| Persona and voice rules | `content/prompts/answer_style.md` | ~370 |
| Core rules and output format | `content/prompts/agent.md` | ~1,050 |
| The 4 capabilities and their arguments | `agent/capabilities.py` (`what`, `args`) | ~320 |
| Department list, one line each | each manifest's `about` | ~220 |
| Account field names for slots | `agent/slots.py` | ~140 |
| Cards playbook | `content/departments/cards/playbook.md` | ~295 |
| Deposits playbook | `content/departments/deposits/playbook.md` | ~225 |
| Loans playbook | | ~160 |
| General playbook | | ~115 |
| Digital playbook | | ~105 |
| Investments playbook | | ~100 |
| **Total** | | **~3,100** (playbooks: ~1,000, 32%) |

**User message**: this turn only, never cached:
- call memory: the department so far, one ledger line per earlier turn, open tasks;
- caller details (senior citizen, tenure asked, …);
- verified or not; if verified, the holdings index (slot names, no values);
- the search passages, whole, with source and date (the largest and most variable part; a rate card is long);
- the last 4 turns, word for word;
- the caller's words.

Without passages it is about 80–200 tokens. The second call (only after a read capability) adds the first answer's
header and what the capability found.

### 6.2 Caching (corrected 22 Dec)

**What this section said before, and why it was wrong.** It said the system message "is cached after the first call",
as on OpenAI's own API. That was never checked against Bedrock. Office A2, 21 Dec, measured it:

| Call | Cached tokens |
|---|---|
| First LLM call of every turn | **0**, every turn |
| Second call within a turn | ~4,300–5,400 (nearly all of the first call's prompt) |

Bedrock's page for GPT-5.6 explains it: in the automatic (implicit) mode, "a request reads the cache only if it
starts with an entire earlier request". A turn's second call starts with the whole first call, so it hits. The next
turn shares only the system message with the last request, so it never does. Reusing a shared part needs an
**explicit breakpoint**, and for GPT-5.6 Luna the model card says explicit caching is "Responses API only": not
Converse (what we used), not InvokeModel, not Chat Completions.
([Bedrock prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html), the GPT-5.6 Luna
model card.)

**Measured, then decided (22 Dec):** an office route test sent the same 14 turns through ConverseStream and the Responses
API, alternating. Both passed 13/14; median first token 944 vs 988 ms; whole reply 1,034 vs 1,022 ms. The cache saved
no time at ~3,400 tokens. Converse hit the cache only when the exact same request was sent twice (round 2), which a
live call never does; in the office A2 calls Converse reused 0 tokens across turns and Responses 3,301. Same speed and
answers, lower cost: **the Responses route is the default**, with ConverseStream as its automatic fallback and a setting.

**The Responses route (`BEDROCK_STREAM_API=responses`):** same service, region, `in.` profile and key or IAM role, with a breakpoint right after the system message:
- `BEDROCK_CACHE_MODE=implicit` (default): the system message is reused across turns and callers, and a turn's second
  call still reuses its first (Bedrock's automatic breakpoint on the latest message);
- `explicit`: only the system message is cached; the caller's masked words never are (a privacy option);
- `store` is false: the API keeps nothing;
- if Bedrock refuses the Responses request (400/403/404, before any word), the brain logs it once and streams through
  Converse from then on, so a call never fails because of this. `BEDROCK_STREAM_API=converse` forces the old route.

Prices (model card, India profile, per million tokens): input $0.22, cache write $0.275 (1.25×), cache read $0.022
(a tenth), output $1.32. A cached prefix lasts at least 30 minutes and is shared by all callers that reach the same
server. Expected after the fix: the first call of turn 2 onwards shows ~3,000 cached tokens. Not yet measured.
- A test checks the system message is byte-identical across callers, languages and turns.
- Speed & cost on `/calls` counts Vaani's calls (since 21 Dec) and which route each used (`api`).

### 6.3 Should only the current department's playbook be sent ("two-tier")?

The idea: Tier 1 always (persona, rules, capabilities, department list, ~1,800 tokens); Tier 2 only the current
department's playbook (~200–500 tokens), swapped when the caller changes topic.

| Argument heard | Correct? | Why |
|---|---|---|
| "All six together costs nothing extra after turn 1 because of caching" | Mostly, **once the Responses route is live** | Cached tokens are fast and a tenth of the price; on Converse they were never reused across turns (§6.2) |
| "All six together means a topic switch is handled in one pass" | **Yes, and it is the main reason** | With only one playbook, a switch turn either answers without the new rules or needs a second LLM call (about half a second) |
| "Two-tier would lose the cache on every topic switch" | **No** | The cache is shared across callers: each department's version would stay cached while calls keep coming |
| "Two-tier loses cross-department rules on the switch turn" | Partly | Lost card → fraud is caught in code anyway; "no investment advice" would be missed on the switch turn |
| "Past ~8 departments, the prompt hurts first-token time" | Unproven | All 15 departments of the domain map ≈ 5,000–6,000 tokens, still cached; measure, don't guess |

**Decision (ADR 0006, "Prompt size")**: keep every playbook in the prompt for now, and split when **any** of these
happens:

| Trigger | How it is noticed |
|---|---|
| The system message passes ~6,000 tokens | `test_the_system_message_stays_within_its_budget` fails |
| Turns whose prompt is cached get slower on Bedrock | Speed & cost on `/calls`, the office A2 run |
| One department's rules show up in another's answers | Conversation packs, real-call reviews |

When it is done, only `agent/prompt.py` (how the prompt is put together) and the switch turn in `agent/turn.py`
change. The playbook files and packages stay as they are.

Bigger savings than splitting, for later: the passages (uncached, larger than all playbooks together) and the core
rules file (~1,050 tokens, bigger than any playbook).

---

## 7. The review of 21 Dec: four issues, before and after

(What the office runs found afterwards, 21-22 Dec, and the fixes, including the search change: see
[`vaani-office-findings.md`](vaani-office-findings.md).)

### Issue 1: a lost card said in Hinglish could reach the cards department

| Before | After |
|---|---|
| The fraud word list caught "my card is lost", "chori ho gaya", "कार्ड खो गया", but not "mera card kho gaya", "kahin gir gaya", "gum ho gaya", "card mil nahi raha", "I can't find my card" | Those are in the list now (`services/guard.py`), for v1 too |
| Those sentences reached the model; the cards playbook said "lost = fraud", so they still ended in v1's fraud flow, but one LLM call later, and the model could pick `card_action` instead | Two nets: **(1)** the word list, before the model; **(2)** `card_action` carries a `reason`; code sends lost, stolen or "not with me" to v1's fraud journey (`Capability.hands_over`) |
| — | Kept out on purpose: "card mila nahi" (not delivered), "OTP nahi mil raha", "what happens if I lose my card", "block my card" |

```
"mera card kahin gir gaya hai"
   → fraud words match → v1 fraud journey (no LLM call)
"please block my card, I think I left it at the restaurant"   (no fraud word)
   → model: @dept cards @do card_action {"type":"block","reason":"not_with_me"}
   → policy: hands_over says "risk (card not_with_me)" → v1 fraud journey (nothing said yet)
```

### Issue 2: the early search started only after the caller had finished

| Before | After |
|---|---|
| Pipecat already sent the words so far while Smart Turn decided ("prepare") | Same |
| The brain used them for v1's understanding LLM call, **even with Vaani on**: a paid Bedrock call Vaani never used | With Vaani on, that call is gone |
| Vaani's search and PII check started at the end of the turn | On a held turn they start during the hold; the turn adopts them if the final words are the same, and restarts them if not |

```
Before:  caller stops ── hold (Smart Turn) ──┤ turn: PII + search ── wait ≤350 ms ── LLM
After:   caller stops ── hold: PII + search ─┤ turn: (already done or nearly) ────── LLM
```

It helps only on held turns (Smart Turn said "not finished", or the silence timeout ran). When Smart Turn says
"finished" at once there is no hold, and the search starts at turn start beside the PII check, as before. On a held
turn, the time saved is the length of the hold, up to the length of the search. How often turns are held, and the
real saving, show in the trace: `prepared: true` and `search_head_start_ms`. Not yet measured on the office laptop.

### Issue 3: a side question during a card confirmation lost the confirmation

| Before | After |
|---|---|
| "Shall I block your debit card ending 4455?" → "Wait, what is the FD rate?" | Same |
| The whole turn went to **v1**; v1 re-asked the confirmation only in some cases | Vaani takes it: the cards department lists the questions it guards (`guarded`) |
| — | The confirmation is **parked** in call memory; the FD rate is answered; then code says "Now, back to your earlier request." and the same question, word for word; "yes" then blocks the card |
| — | "No, leave it" with the side question drops it; a parked request goes stale after 4 turns; at most 3 parked |

```
T5 Caller: Please block my debit card temporarily      → keypad check → "Shall I block your debit card ending 4455?"
T6 Caller: What is the RD rate first?                  → parked: the confirmation
   Agent:  "Our recurring deposit pays 6.75% …  Now, back to your earlier request. Shall I block your debit card
            ending 4455?"                               → the confirmation is open again (fresh timer)
T7 Caller: yes                                          → v1's code blocks it, reads it back, audit, reference number
```

Why not ask "Shall I stop blocking your card first?": it costs the caller a turn. Answering, then coming back, is
what a human agent does.

### Issue 4: is the ~3,100-token prefix really cached on Bedrock?

| Before | After |
|---|---|
| Assumed | A test checks the system message is identical for every caller and turn (so it can be cached) |
| Speed & cost didn't count Vaani's calls at all | It does: tokens, cached tokens, hedged copies, the route used |
| Office A2, 21 Dec: **0 cached on every turn's first call** (Converse can't reuse a shared part for GPT-5.6) | 22 Dec: the Responses API with a breakpoint after the system message (§6.2); to be measured in the next A2 |

---

## 8. What is still skipped, and why

| Skipped | Why | When |
|---|---|---|
| Fraud, complaints, payments, sales, priority as Vaani departments | v1's fraud flow is tested and starts in code with no LLM call: moving it saves no time | Next department to move; the structure is ready |
| A general task stack (any request, any topic) | The risky case (a guarded bank change) is covered; v1's agenda handles several requests | When packs show requests being lost |
| Two-tier prompt | §6: small, cached, and switches are free today | When a trigger in §6.3 fires |
| Searching on partial words while the caller still speaks | Each pause already starts it; more searches would queue on the office CPU (what broke the third A2 run) | With a GPU or a faster embedder |
| Per-department fixed lines and conversation packs | The format exists; writing them is B2 work | B2 |
| Reporting which sentences were heard before a barge-in | Needs wiring in the voice layer | Separate piece |
| Structured rate table | The RD rate isn't in the KB anyway; the passage-note picks the right row for FDs | When the bank sends rate tables |
| ZDR (data retention) check on Bedrock | Needs AU's AWS admin | Before UAT |
| A credit card refusal offers the debit card team | Small: `team` is one per department | With per-department teams |

---

## 9. The tech team's first questions (20 Dec), with what was built

### 9.1 "Not every question needs a KB search. Let the agent decide."

Agree that not every turn needs a search. But **if the LLM is the only one that can start a search, every product
question pays a second Bedrock round trip** (~1–2 s): call → "search" → wait → call again. Product questions are the
most common calls. So both decide, at different times:

| Who | When | Rule (as built) |
|---|---|---|
| Code (search gate, no LLM) | During the end-of-turn hold, or at turn start | Search early if ≥ 3 words, not a plain yes/no, not a keypad entry, not fraud words. Own-data questions don't wait for it |
| The LLM | In its one call | Early passages there and fitting: answer. Not fitting: `@do kb_search` with its own query → second call. Same words as the early search: its result is reused |

Caveat from our own logs: **search itself was the bottleneck** on the office laptop (embedding 5–27 s when two
brains shared the CPU). Early search hides a few hundred ms; it cannot hide 20 s.

### 9.2 "How does one streamed call work? What is static, what is dynamic? Won't the prompt overflow?"

See §6. The plan estimated ~4,500–5,000 tokens per call with ~2,500–3,000 cached. Built: ~3,100 cached + ~100–2,000
per turn (mostly passages). If capabilities grow past ~50, keep full schemas only for the current department.

**The holdings index is not the customer's whole data.** It is a list of what they hold, with slot ids and no values
(D2). Values stay in code. Transactions are never in it: they are a capability with filters.

### 9.3 "A long call: turn 12 refers to turn 1. How does the agent know?"

Three layers, as built:
1. **Caller facts** (v1, kept): senior citizen, preferred language, the tenure asked, sent every turn.
2. **Ledger** (`AgentMemory.ledger`): one line per earlier turn, department and outcome, the caller's masked words
   shortened, never a figure we said. Last 12 lines sent.
3. **Last 4 turns word for word.**

### 9.4 "Bridge line + parallel tool call, then a second LLM call?"

Built, with one change: when the model writes nothing before `@do`, code says "One moment, let me check that." so
the caller is never left in silence. A capability has 4 s (`AGENT_CAPABILITY_TIMEOUT_S`); after that the caller hears
an honest "I'm having trouble getting that right now". Actions don't use a second call: code's confirmation line is
said instead.

### 9.5 "What is the call state? A class? What is stored and what is sent?"

The plan had one `CallState` class. Built: Vaani's part is a dataclass `AgentMemory` (`agent/memory.py`), saved in
`sessions.state` with v1's columns, which stay (auth, pending question, facts):

```python
@dataclass
class AgentMemory:
    department: str          # last department
    language: str
    turn: int
    ledger: list[str]        # one line per turn
    tasks: list[Task]        # unfinished requests: waiting for the keypad code, failed, unknown, or parked

@dataclass
class Task:
    capability: str; args: dict
    status: str              # open | waiting_code | parked | done | failed | unknown
    turn: int
    pending: dict | None     # parked: v1's open question, restored on resume
    question: str            # parked: its words, said again
```

Sent to the model: department, turn, the ledger, open tasks (names and status only), caller facts, the holdings
index. Never sent: customer ids, values, OTP/PIN, raw bank responses.

### 9.6 "Barge-in: what is remembered?"

Not built yet (§8). The record stores interrupted turns; the plan is that history keeps only sentences actually
played, reported by Pipecat sentence by sentence.

---

## 10. The Vaani folder (git worktree)

The current stack keeps running untouched as the fallback while Vaani is built and compared. A plain copy would
drift, so Vaani is a **git worktree**: a separate folder on its own branch (`vaani`), same history.

| Need | How |
|---|---|
| Separate folder | `git worktree add ..\Voice-vaani -b vaani` (office: `D:\Projects\Voice-vaani`) |
| Separate containers and database | `docker compose -p vaani …`, ports 8100 / 3100 / 5434 |
| Code and content | `brain/app` and `brain/content` are mounted read-only into the brain container: copy files, then `docker compose restart brain` |
| Same tests | `tests/` comes along; the conversation set runs against either stack |
| Fallback | `main` folder, its containers, untouched |

**Office laptop caution:** Docker there has ~7.4 GB of memory, and each brain loads bge-m3 and the PII model. Two
brains at once made embedding take 5–27 s. **Run one stack at a time.**
