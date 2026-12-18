# The plan: AU voice agent, version 2

**Status (18 Dec 2026):** planning. Phase 0 not started. Nothing in this plan has been built yet.

## 1. The goal

> A caller rings AU Small Finance Bank and talks to the agent as they would to a good human agent: in English, Hindi
> or Hinglish, changing topic, asking two things at once, correcting themselves. The agent understands, keeps track,
> answers in its own words from the bank's documents and the caller's own data, does the few allowed card actions
> after a clear "yes", and hands over to a person with context when it should. It **never states a figure it was not
> given**, never shows data before the caller is verified, and **starts speaking within about 1.5 seconds** of the
> caller finishing.

Three things are measured against this goal, every time:

| Measure | Target | Today (best known) |
|---|---|---|
| **Correct** (conversation set, judged) | ≥ 95% of conversations fully correct; 0 invented figures; 0 data before verification | Not measured as a whole (smoke 19/24 on Groq, 17 Nov; never on Bedrock) |
| **Fast** (caller stops → first audio of a real answer) | P50 ≤ 1.5 s, P90 ≤ 2.5 s, no turn over 5 s | P50 ~2.2 s (13 Dec, pick-1); Bedrock spikes to 8–9 s |
| **Natural** (topic switch, correction, two requests, barge-in) | ≥ 90% handled on the conversation set and the voice bench | Not measured as a whole |

**Goal-based, not bug-based.** Work is chosen because it moves one of these three numbers on the conversation set,
not because one call went wrong. A bad call still becomes a test (`AGENTS.md`), but the fix must be general: **no new
phrase regex and no new fixed sentence to patch a single call.**

## 2. Working rules for this plan

These are in addition to `AGENTS.md`.

1. **No double code.** One thing is done in one place. Before adding something, look for what already does it and
   change that instead.
2. **Delete in the same change.** When a file, function, setting, sentence, prompt, route, page or test stops being
   used, it is deleted **in the same change** that made it unused, together with:
   - its tests, fixtures and test data;
   - its settings in `config.py`, `.env.example`, `compose.yaml`, `deploy/eks/`;
   - its entries in `catalog.json` / language files;
   - its mentions in `PROJECT-GUIDE.md` §33, READMEs and `AGENTS.md`;
   - its UI page, API route and the UI calls to it.
   A change is not finished while `grep` still finds the old name anywhere (except ADRs and the archive, which are
   history).
3. **The only allowed overlap** is old engine and new engine for **one banking domain while it is being moved**
   (Phase 4). The overlap ends when that domain passes its tests: the old path for that domain is then deleted in
   the same change. No domain stays in both engines longer than one migration step.
4. **Small files.** Aim for under ~400 lines per Python file, one job per file. A file above 600 lines is split when
   it is next touched for real work (not as a separate refactor).
5. **Measure before and after.** Every phase has an exit condition in numbers. "No worse" means on the conversation
   set and the latency figures, not "the tests pass".
6. **Paid tests are targeted.** Office-laptop runs are listed in `office-tests.md` with their size. Nothing paid runs
   "just to see".

## 3. Where we agree with the outside review, and where we differ

The two pasted reviews (18 Dec) and our own analysis mostly agree. Where they differ, this is what the plan takes:

| Topic | Outside review says | Our earlier plan said | **This plan** |
|---|---|---|---|
| Order of work | Design the bank first, then the engine | Build the new engine early | **Design first** (Phase 1), but keep it short: 1–2 weeks, not months |
| Own-data replies | Keep deterministic rendering for figures; LLM may phrase around typed facts | LLM writes, a checker checks | **Both, joined:** the LLM writes the sentence, but **every figure, date and card or account number is a slot** (`{fd.2.maturity_date}`) that code fills from the data. The LLM never types a number. See §5.4 |
| Templates (148 bank lines) | Don't delete before knowing which are legally needed | Cut to ~40–60 locked lines | **Sort them first** (Phase 1): legally or operationally required → keep as locked lines; the rest go when their domain moves |
| Regex corrections (50) | Don't remove until the new understanding beats them | Remove | **Remove per domain**, only after that domain's conversations pass on the new engine |
| PM flow editor | Find out whether the business needs it | Remove | **Owner: not a priority.** Freeze it now (no new work); delete with the balance and block flows when those domains move. See `decisions.md` D3 |
| Capability list as the single source | Keep products, capabilities, policies and workflow states separate but linked | One capability list | **Three linked lists** (domain map, capabilities, policy), as the review says |
| Hedged Bedrock requests | Measure whether spikes are independent first | Test first | **Already built** (18 Dec, `LLM_HEDGE_AFTER_MS=1800`). Now measure on real calls whether the second copy wins; keep or switch off on that evidence |
| Two LLM calls in a row | Still two waits; reduce serial calls | Shorter prompts | **One call for most turns** (§5.3): search starts before the call, the verified caller's facts are ready, and the call answers directly. A second call only for actions and misses |
| GraphRAG / knowledge graph | Not a starting need | Not mentioned | Agree: **not now**. Structured rate tables + hybrid search first |
| LangGraph | Optional | Rejected | **Not used.** Our state is small and code-owned; see `industry-research.md` |

## 4. The target design

### 4.1 Seven layers, one process

The outside review's seven layers are right as **a way to organise code**, not as seven services. It stays one brain
process (Pipecat inside it, ADR 0038), plus the media gateway for phone calls.

| Layer | What it does | Where it lives (target) |
|---|---|---|
| 1. Voice gateway | Phone (CUBE → LiveKit SIP) and browser (WebRTC) | `gateway/`, `pipecat_agent/server.py`, `phone.py` |
| 2. Speech | Sarvam STT (with pre-roll), Silero VAD, Smart Turn v3, barge-in, Sarvam TTS | `pipecat_agent/` |
| 3. Understand and plan | **One LLM call**: what the caller wants (dialogue act + capability + arguments) **and**, when it can, the answer | `brain/app/agent/turn.py` (new) |
| 4. Orchestrator and policy | Call state, task stack, verification, consent, interrupts, guarded steps | `brain/app/agent/state.py`, `policy.py` (new) |
| 5. Capabilities | Bank reads, card actions, search, rate tables, tickets, handover | `brain/app/capabilities/<department>.py` (new; replaces parts of `personal.py`, `actions.py`, `journeys.py`) |
| 6. Compose and check | Fill slots with facts, locked lines, checks before speaking (figures, PII, action status) | `brain/app/agent/compose.py`, `check.py` (new; grows out of `numbers.py`, `guard.py`, `says.py`) |
| 7. Speech out | Sentence by sentence to Sarvam TTS, cancel on barge-in | `pipecat_agent/` |

Cross-cutting, kept as they are: audit, call records, metrics, the test framework, releases of content (simplified).

### 4.2 One turn, step by step (target)

```
Caller speaks ─► Pipecat: Silero + pre-roll + Sarvam STT (+ interim words)
   │
   │  (while the caller is still talking or Smart Turn is waiting)
   ├─► EARLY: search starts on the words so far; the verified caller's fact sheet is already in memory
   │
Caller stops ─► Smart Turn says "finished"
   │
   1. Fast path in code (no LLM): keypad code, bare yes/no/number for the open question, greeting, silence
   2. ONE LLM call (streamed), given: call state + task stack + open question + department list
      + top search passages (if any) + the caller's fact sheet (if verified; slots only, see D2)
        → it either answers directly (most turns), with slots for every figure,
        → or asks for a capability (an action, a fresh search, a read not in the sheet) + a short "let me check" line
   3. Policy (code): is this capability allowed now? (verified? "yes" given? people-only? fraud first?)
   4. Run the capability; if a second LLM call is needed, it gets only that department's rules
   5. Compose: fill slots from data; add locked lines (consent, disclosures, OTP prompts)
   6. Check: every figure came from a slot or a KB passage; no PII; an action is described only as its real status
   7. Speak sentence by sentence; update the call state and task stack
```

### 4.3 What makes it agentic, and what keeps it safe

| The LLM decides | Code decides |
|---|---|
| What the caller means, in any wording or language | Whether the caller is verified |
| Which of several requests to take first, how to phrase, when to ask a clarifying question | Whether a capability is allowed now, and with which arguments |
| Which department and capability fit | Every figure, date, account or card number (slots) |
| How to explain a KB answer in plain words | Consent ("yes") before a card action; what goes to people |
| Whether a topic switch, correction or "the other one" happened | Priority interrupts (fraud, ask for a person) and guarded steps |
| | What is said in legally fixed moments (locked lines) |

This is the pattern the production platforms use (Sierra, Decagon, Agentforce, Rasa CALM, OpenAI's agent guides):
the model reasons and talks, tools and policy are code. See `industry-research.md`.

### 4.4 Three linked models (from the review)

| Model | File (design) | What it is | Links to |
|---|---|---|---|
| Banking domain map | `domain-map.md` → later `brain/content/domains/*.json` | Departments → products → what callers ask | each ask → a capability, or "people only", or "not supported" |
| Capability registry | `capabilities.md` → later `brain/app/capabilities/registry.py` | What the agent can do: arguments, access, result, failure states | each capability → a data source and a policy row |
| Policy and state rules | `capabilities.md` §3–4 → later `brain/app/agent/policy.py`, `state.py` | Who may do what; how the call moves (free switch, priority interrupt, guarded step) | each sensitive capability → its rule |

### 4.5 Content (`brain/content/`) after the change

| Today | Target |
|---|---|
| `catalog.json`, 107 KB, 12 sections in one file | Split by job: `domains/<department>.json` (asks, capabilities, locked lines of that department), `lines.json` (shared locked lines), `pronunciation.json`, `settings.json` (departments, TAT days). Plain JSON, no new library |
| 307 messages × 3 languages | ~40–80 locked lines × 3 (legal, consent, OTP, handover, fallback). The rest is written by the LLM with slots |
| `intents` (15), `patterns` (9), `flows` (2), `tree` (9 domains) | Replaced by the domain map + capability registry. Deleted when unused |
| `understand.md` (57 lines, a long form to fill) | `turn.md`: the department list, the capability list (one line each), the slot rule, the answer rules. Shorter and stable at the top (for caching) |
| `answer_rules.md`, `answer_style.md` | Folded into `turn.md` plus one small rules file per department, loaded only when that department is in play |
| `copilot_*`, `judge.md`, `summary.md`, `translate.md` | Kept (background work, not on the caller's critical path) |
| `turn_completion.md` | Folded into `turn.md` (the one call can say "caller not finished") |

## 5. Key design choices, explained

### 5.1 Why not LangGraph, Pipecat Flows or GraphRAG

- **LangGraph:** our state is small (one call, a short task stack) and must be owned by code for audit. LangGraph adds a
  large dependency, its own state store and graph runtime, and solves problems we don't have (long-running,
  multi-agent, checkpointing across days). The bank's security team would have to approve it. Not needed.
- **Pipecat Flows:** would move bank logic into the voice layer, against ADR 0034 and 0038 (Pipecat is voice only).
- **GraphRAG:** our KB is five documents and a rate sheet. Hybrid search answers it. Revisit only if the conversation
  set shows multi-hop questions failing.

### 5.2 Why the department tree helps (and its limit)

It groups capabilities, their rules and their locked lines, so the second LLM call (when needed) loads only that
department's rules: smaller prompt, less confusion. The one main call sees **every** department in one line each, or
a switch to another department cannot be heard. A tree alone does not remove rigidity: if each branch keeps templates
and regexes, it is the same system in folders.

### 5.3 One LLM call for most turns (the main latency change)

Today every turn pays understanding (~1.1 s) and then, for KB and some own-data questions, an answer call (~1.2 s
to first token). The opener line hides part of the second wait. Target:

| Turn type | Today | Target |
|---|---|---|
| Small talk, yes/no to an open question, keypad | Mostly code | Code (no LLM) |
| KB question | Understand → search → answer (2 calls) | Search starts early on the words; **one call** with passages answers directly. If the passages don't fit, the call asks for a new search (2 calls, as today) |
| Own-data question (verified) | Understand → bank read → template | Fact sheet already read at verification (the mock bank reads the whole customer in ~0.15 s); **one call** answers with slots |
| Card action | Understand → policy → confirm → act → template | Understand (one call) → policy → locked confirm line → act → composed result |
| Fraud / person | Code-routed | Code priority interrupt, locked line, handover |

Risk: the one call's prompt is bigger (passages + fact sheet), and Bedrock's wait grows with prompt size (measured:
tiny prompt 0.6 s, real prompt 1.1–4.4 s). Test **L2** in `office-tests.md` measures this before we commit. If a
bigger prompt costs more than the second call saves, we keep two calls and make each smaller.

### 5.4 Slots: the LLM writes the sentence, code writes the numbers

The fact sheet given to the LLM names each fact: `acct.1.available`, `fd.2.maturity_date`, `card.cc1.last4`,
`loan.1.next_emi_amount`. The LLM writes "Your FD of {fd.2.amount} matures on {fd.2.maturity_date}." Code fills the
slots with correctly formatted values (₹, lakh/crore, Hindi numerals where needed, dates spoken properly).

- Wrong number: impossible, the LLM never types one. **Wrong fact** (it picks `fd.1` instead of `fd.2`) is possible,
  so the checker also tests that the slot's object matches what the caller asked (same account/card/FD the task is
  about), and the conversation set tests it.
- KB answers still contain figures typed by the LLM from passages; the existing figure check stays for them, made
  stricter (a figure must appear in a passage **with the same unit**).
- Whether actual values (not just slot names) go to Bedrock is decision **D2** (needed only for reasoning like "can I
  pay my EMI from this balance?").

### 5.5 Call state: a task stack with three kinds of move

| Move | Example | Rule |
|---|---|---|
| Free switch | Mid-balance, "what's the FD rate?" | New task on top; the old one paused and offered back once ("Shall I go back to …?") |
| Priority interrupt | Anything → "someone used my card" / "give me a person" | Jumps ahead at once, in code; fraud line and handover path |
| Guarded step | Waiting for OTP digits, or for "yes" to block a card | Ask before leaving: "Shall I stop blocking the card and look at loans?" |
| Correction | "No, the other card" / "I said 3 years, not 2" | Changes the current task's arguments; no new task |
| Cancel | "Leave it" | Pops the task |

Replaces today's pending-question holders, `agenda.py`'s special cases and the topic-switch regexes.

## 6. Phases

Each phase ends with an exit condition in numbers. A phase does not start until the one before has met its exit.

### Phase 0: clean start (1–2 days)

- Commit the work now uncommitted in the working tree (the 18 Dec fixes; the owner decides when).
- Delete stale things found in the audit (`current-state.md` §5): untracked `pipecat/` folder (old venv and cache),
  `ui/app/voicetest/` redirect if nothing links to it, `sarvam-check/` clips (move to `tests/voice/` or delete), and
  check `docs/loop-wiki/`, `docs/my-work-log/` with the owner.
- Freeze: no new journeys, flows, templates or regexes from now on. Bugs on the old engine get a test, and a fix only
  if it blocks UAT.
- **Exit:** clean `git status`; offline tests pass; this plan agreed.

### Phase 1: design the bank and the calls (about 1–2 weeks, mostly documents)

1. **Domain map** (`domain-map.md`): every department, product and caller ask; source for each (AU KB documents first,
   AU's public site second, marked "to confirm with AU" where unsure).
2. **Ask → capability matrix:** each ask maps to a capability, "people only", or "not supported (say so and offer X)".
3. **Capability registry** (`capabilities.md`): arguments, access level, result, failure states, data source.
4. **Policy matrix:** verification, consent, people-only, disclosure limits per capability.
5. **State rules:** free switch, priority interrupt, guarded steps, correction, cancel.
6. **Sort the 307 messages:** keep (legal / consent / OTP / handover / fallback) vs let the LLM write. Owner signs off.
7. **The conversation set: about 150 whole conversations**, built from the domain map (not from past bugs only):
   every department, the three ask kinds (public, own data, action), switches, corrections, two-in-one, Hindi and
   Hinglish, attacks. Reuses `tests/conversation/` packs (smoke, regression, attacks are folded in, not copied).
8. **Baseline:** run the set once on the current engine on Bedrock (office laptop, ~150 conversations, see
   `office-tests.md` B1) and the latency tests L1–L3.
- **Exit:** every ask in the domain map has a capability or an explicit "not supported"; the set exists; the baseline
  numbers are recorded in this file.

### Phase 2: speed and voice (about 1 week, overlaps Phase 1)

Only changes with measured evidence (`latency.md`, `voice-pipeline.md`):

- Hedging: read the real-call numbers; keep, retune or switch off (`LLM_HEDGE_AFTER_MS`).
- Bedrock: the prompt-size curve (L2) and the model comparison for the planning call (L3, only if needed).
- Speech: one Sarvam piece per turn vs today (V1); Smart Turn threads; TTS first-audio (Pipecat 440 ms vs built-in
  240 ms); the "stop" word not heard; bench B (600 ms pause drops the rest).
- CPU: embedder, PII model and Smart Turn thread budget on the EKS node size (2 real cores).
- **Exit:** P50 first audio ≤ 1.8 s on the voice test without a correctness drop; every remaining slow stage has a
  named cause.

### Phase 3: the new core, behind a switch (about 2 weeks)

- `brain/app/agent/` (turn, state, policy, compose, check) and `brain/app/capabilities/` (by department), behind
  `DIALOGUE_ENGINE=v2` (default `v1`).
- First domains: **products (KB answers)** and **account reads (balance, transactions, FD, loans, cards)**: the most
  common calls and the clearest test of one-call answering and slots.
- **Exit:** on the conversation set for those domains, v2 ≥ v1 on correctness, 0 invented figures, 0 data before
  verification, and P50 first audio at least 0.5 s faster.

### Phase 4: move domain by domain, deleting as we go (about 2–3 weeks)

Order: cards (actions) → fraud → complaints and tickets → handover → sales leads → small talk and basics.

For each domain, **in one change**: move it to v2; its conversations pass; **delete its v1 code, templates, regexes,
journey and flow entries, and their tests**; update `PROJECT-GUIDE.md` §33 and §34.

When the last domain moves: delete `conversation.py`'s v1 paths, `understanding.py`, `personal.py`'s templates,
`journeys.py`, `flows.py`, `flowtests.py`, `workflows.py`, the `DIALOGUE_ENGINE` switch itself, and the `/journeys`
flow editor (if D3 says so). Write ADR 0040's "done" note.

- **Exit:** one engine; correctness ≥ 95% on the set; latency targets in §1 met or the gap explained.

### Phase 4b: the PM's playbook editor (optional, about 1 week)

Replaces the flow editor on `/journeys`: per-department playbooks in plain words, capability switches (can only
tighten), locked lines, settings, tests and releases (kept from ADR 0032). Design in `pm-control.md`. Only when the
owner wants it; the core does not depend on it.

### Phase 5: production hardening (before UAT traffic)

Load and soak on the EKS node size (the `load/` suite), failure tests (Bedrock down, Sarvam down, bank slow),
audit and observability checks, handover end to end through the gateway, release controls, then a controlled UAT
rollout.

- **Exit:** AU's UAT checklist passes; the numbers hold under the expected call volume.

## 7. What we keep, change, move and delete

The detail of each file is in `current-state.md`. In summary:

| Keep as is | Change | Delete (when its domain moves, with its tests) | Delete now (Phase 0) |
|---|---|---|---|
| Pipecat voice layer, gateway, keypad OTP, audit, call records, metrics, test framework, search (bge-m3 + pgvector + FTS + RRF), mock bank, smalltalk | `conversation.py` (1,876 lines) → `agent/` files; `personal.py` (computation kept, templates go); `numbers.py`/`guard.py`/`says.py` → `agent/check.py`; `agenda.py` → task stack; content split (§4.5); prompts (§4.5) | `understanding.py` regex corrections; 148+ bank templates (except locked); `journeys.py`, `flows.py`, `flowtests.py`, `workflows.py`, `releases.py` flow parts; `capabilities.py` (replaced by the registry); intents/patterns/tree in `catalog.json` | untracked `pipecat/`; stale redirect pages; scratch clips (see Phase 0) |

The **built-in voice engine** (`brain/app/voice/`, ~1,900 lines) duplicates Pipecat. Keeping it is decision **D4**.

## 8. Decisions needed

See `decisions.md`. In short: D1 slots for own data; D2 whether real values go to Bedrock; D3 the PM flow editor;
D4 the built-in voice engine; D5 the latency target; D6 the order of domains.

## 9. Change log of this plan

| Date | Change |
|---|---|
| 18 Dec 2026 | First version, after the rigidity review, the two outside reviews and the latency findings |
