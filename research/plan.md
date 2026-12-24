# The plan: Vaani (AU voice agent, version 2)

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0006).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

**Status (20 Dec 2026):** Phase 0 done (folder, compose, ADR 0006). Phase 3's core is built early for products and accounts (`brain/app/agent/`, `brain/app/capabilities/`), with offline tests; the early search (Phase 2's first item) is in. Next: office tests S4, A1, A2 (`vaani-office-setup.md` (removed, in git)), then the conversation set (B2).
Proof-of-concept stage: AU gives no official call reasons, fixed legal lines, fraud procedure or servicing list yet;
**we decide sensible assumptions** and mark them, to be replaced when AU validates the POC.

## 1. The goal

> A caller rings AU and talks to Vaani as to a good human agent, in English, Hindi or Hinglish: changing topic, asking
> two things at once, correcting themselves. Vaani understands, keeps track, answers in its own words from the bank's
> documents and the caller's own data, does the allowed card actions after a clear "yes", and hands over with context.
> It **never states a figure, status or date it was not given**, never shows data before verification, and **starts
> speaking within about 1.5 seconds** of the caller finishing. It must clearly beat AU's vendor recordings.

| Measure | Target | Vendors (recordings) | Us today |
|---|---|---|---|
| **Fast**: caller stops → first audio of the real answer (D5 method) | P50 ≤ 1.5 s, P90 ≤ 2.5 s, none over 5 s | P50 2.8–3.6 s, max 5.0 s | ~2.2 s P50 on the voice test; office turns 6–8 s (search problem), Bedrock spikes to 21 s |
| **Correct**: conversation set, judged | ≥ 95%; 0 invented figures/statuses; 0 data before verification | Not judged yet | Smoke 22/24 on Bedrock |
| **Natural**: switch, correction, two requests, barge-in; short answers | ≥ 90% handled; answers ≤ ~15 s of speech | Monologues up to 25 s | Not measured as a whole |

**Goal-based, not bug-based:** work is chosen because it moves one of these numbers. A bad call still becomes a test,
but the fix is general: no new phrase regex, no new fixed sentence to patch one call.

## 2. Working rules

1. **Build in a separate folder, on a branch** (`vaani`, as a git worktree; `architecture-explained.md` §5). The
   folder starts as a full copy of today's code; all the rework and reorganising happens there. The current folder and
   its containers stay as they are: the fallback and the comparison. `main` gets only fixes that block the demo.
   Reorganising: the decision core is rebuilt in new folders; working parts (search, voice, mock bank, UI) are split
   into small files **when a phase touches them**, not moved for looks alone (each move risks breaking what works).
2. **No double code inside the new code.** One job, one place. Look for what exists before adding.
3. **Delete in the same change** whatever a change makes unused in the new code: with its tests, settings, catalogue
   entries, docs mentions, routes and UI. A change is not done while `grep` still finds the old name.
4. **Not deleted for now (owner's decision):** the PM flow editor and journeys (D3) and the built-in voice engine (D4).
   They are ignored by the new core. Only a part that gets in the way of the new core is removed, and that is noted.
5. **Small files:** under ~400 lines, one job each.
6. **Measure before and after;** exit conditions are numbers.
7. **Paid tests are targeted** (`office-tests.md` (removed, in git)). One stack at a time on the office laptop (memory).

## 3. The design in one page

Full explanation and today-vs-new comparison: **`architecture-explained.md`**.

```
Caller → Pipecat (Silero + pre-roll + Sarvam STT + Smart Turn; unchanged)
  early: understanding (exists) + gated early search (new)
  1. fast paths in code (exists)
  2. PII masking (exists)
  3. ONE streamed LLM call: [cached] persona, rules, department index, capability list
                            [cached per department] that department's rules
                            [dynamic] call memory, task stack, holdings index (no values), passages, last 4 turns
     → answer as text + slots, and/or a capability request with a bridge line
  4. policy in code (verified, consent, people-only, fraud first, task state, capability switches)
  5. capability runs while the bridge line plays
  6. second, department-scoped call only when a result needs explaining
  7. render slots from trusted data → checks → TTS; record what was actually spoken
```

| Principle | Decision |
|---|---|
| Who owns state | **Code** (D10). The LLM proposes; code keeps the task stack and the status of every operation |
| What the LLM can do | Propose **registered capabilities** with schema-checked arguments; never call anything else (D11) |
| Own-data replies | Text + **typed slots** for every customer-specific fact (figures, dates, statuses, card/account refs, action results). Code resolves each slot from the trusted result and checks it belongs to this customer, this task, this auth state (D1) |
| Data to Bedrock | Slot ids and **derived facts** (e.g. `balance_covers_emi: false`); raw values only for an approved use case (D2) |
| Specialists | Departments are built and tested like specialist agents (own folder, rules, capabilities, tests) but run as **scopes of one call**, not extra LLM hops (`architecture-explained.md` §4.5) |
| Not knowing | Explicit outcomes: can't confirm, unconfirmed status, handover; never turn unknown into success or failure (D12) |
| Source of truth | Live bank data > approved structured tables (rates, fees) > approved documents > LLM general knowledge only for plain explanations (D15) |
| Language and voice | Separate from business rules: language, pronunciation and STT key terms live in their own files (D14) |

## 4. Phases

### Phase 0: set up the arena (2–3 days)

- `vaani` branch as a worktree; compose project `vaani`, ports from `.env` (8100/3100); own database volume.
- **ADR 0006**: one-call agent with scopes, slots, capability registry, code-owned task stack; supersedes ADR 0005 §7
  for the new engine; ADR 0011 stays (frozen, not deleted).
- Office laptop: **S1** (free) names where the 4–6 s outside the LLM go. AU's AWS admin: **ZDR** check and set
  (`compliance.md` §1).
- **Exit:** v2 stack starts beside nothing else on the office laptop and answers like v1 (it is still v1 code); S1 read.

### Phase 1: design two domains (about 1 week)

Domains: **products (KB answers, rates)** and **account reads (balance, transactions, FD, loans, cards)** (D6).

1. Domain map for both, with our assumptions marked (`domain-map.md`).
2. Capability registry entries for both (`capabilities.md` (removed, in git)): schemas, access, results with slot names, failures.
3. Structured **rate table** from the rates PDF (source precedence, D15).
4. Department rules (first playbook text), locked lines for these two (few).
5. **Conversation set, part 1: ~60 conversations** for these two domains: three languages, switches, corrections,
   two-in-one, before-verification attempts, long-call recall (turn 12 → turn 1), plus scenarios rebuilt from the
   vendor recordings once their words are known (R1).
6. Baseline: v1 on that set (B2a, office laptop).
- **Exit:** every ask in the two domains maps to a capability or an explicit "not supported"; set and baseline exist.

### Phase 2: speed and voice (about 1 week; can overlap Phase 1)

1. **Search first** (biggest measured problem): the cause of 5–27 s embeddings (S1), fix, re-measure. Then the gate
   and early search.
2. Bedrock: hedging stays (it worked once in 16); prompt order for caching; L2 (prompt size vs first token) before the
   one call is final; a fallback model in India if needed (L3: GPT-5.6 Terra or a Claude model with an `in.` profile).
3. Voice: TTS first audio 440 → 250 ms (V2); one STT piece per turn (V1); bench B and D; answer length rule.
4. CPU budget per call on the EKS node (C1).
- **Exit:** search P95 < 0.5 s; P50 first audio ≤ 1.8 s on the voice test with no correctness drop; every slow stage
  has a named cause.

### Phase 3: the new core for the two domains (about 2 weeks, on `vaani`)

`brain/app/agent/` (turn, output parser, state, policy, render, checks), `brain/app/capabilities/` (registry +
the two domains), `brain/content/departments/` (rules, locked lines), kill switch, ZDR start-up check, trace fields.
The other domains still run through the v1 code inside the same brain.
- **Exit:** on the set's part 1: correctness ≥ v1 and ≥ 95%, 0 invented figures or statuses, 0 data before
  verification, P50 first audio ≤ 1.5 s, and beats the vendors on every latency row.

### Phase 4: the other domains, one at a time

Order: cards (actions) → fraud → complaints and tickets → handover → sales leads → small talk. For each: design
(as Phase 1), its conversations, build, pass, then remove the v1 path for that domain from the `vaani` branch.
- **Exit:** one engine on `vaani`; set ≥ 95%; latency targets met. Then merge `vaani` into `main`.

### Phase 4b (later, not now): the PM's playbook editor

Noted for later (`pm-control.md`): playbooks per department in plain words, capability switches that only restrict,
locked lines, publish gate. **Deterministic workflows stay in code** (verification, consent, card blocking): the PM
edits guidance and wording, never the safety steps. Built on the existing releases and canary.

### Phase 5: hardening and compliance (before UAT traffic)

Load and soak on the EKS node size; failure tests (Bedrock, Sarvam, bank, search down); handover through the gateway;
the D4 checklist for the built-in voice engine; compliance evidence (`compliance.md`); controlled UAT rollout.

## 5. What happens to today's code

| Kept as is | Reused, moved into the new core | Rewritten | Ignored, not deleted (for now) |
|---|---|---|---|
| Pipecat layer, gateway, keypad OTP, audit, call records, metrics, recordings, test framework, /testing, search, mock bank, releases and canary, PII masking | personal.py computations → capabilities; numbers.py / guard.py / says.py → checks; agenda.py logic → task stack; smalltalk.py, confirm.py → fast paths; capabilities.py → registry | The understanding form and its regex patches; the routing in conversation.py; the 148 own-data templates (for migrated domains) | journeys.py, flows.py, flowtests.py, `/journeys` flow editor (D3); `brain/app/voice/` built-in engine (D4) |

## 6. Change log

| Date | Change |
|---|---|
| 18 Dec 2026 | First version |
| 20 Dec 2026 | Owner's answers to D1–D9, new D10–D15; vendor recordings, L1 and smoke results (`baseline.md`); build on a `vaani` worktree; keep journeys and the built-in engine; two domains first; search moved to the top of Phase 2; compliance and ZDR; explainer for the tech team |
| 20 Dec 2026 (2) | Built: Vaani core (one streamed call, header protocol, slots, policy, capability registry, code-owned memory), early search beside PII, language rule shared with v1; split `turns.py`, `passages.py`, `language.py` out of `conversation.py`; removed `SPEED-PLAN.md`; office probes S4, A1, A2 |
