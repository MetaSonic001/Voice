# ADR-0041: Vaani departments as packages: one engine, product-line departments, actions through v1's tested executor

- **Status:** Proposed
- **Date:** 2026-12-21
- **Deciders:** project owner
- **Builds on:** ADR 0040 (one streamed call per turn). Does not replace it.

## Context

ADR 0040 built Vaani with three "departments" (products, accounts, general). A department was spread over four places:
a name in `agent/policy.py`, a capability file in `app/capabilities/`, a prompt in `content/prompts/dept_*.md` and
mixed tests. Two pieces of department logic lived inside the engine (`agent/tenure.py`, FD rate rows). Cards, fraud
and complaints still went to v1.

That layout works for three departments and fails for ten: no unit to own, review, test, switch off or canary on its
own, and every new department edits the engine. The split by **products vs accounts** also does not match how a bank's
contact centre is organised (IVR menus and back-office teams are per product line: deposits, cards, loans), so one
product line's rules were split across two prompts.

What production agents and research say (checked 21 Dec 2026):

| Source | What it says | What we take |
|---|---|---|
| Decagon, Agent Operating Procedures | Natural-language procedures per domain, compiled with code-based validation; versioned in Git; intent picks the procedure, retrieval is the fallback | A playbook per department (text, PM-editable later) + code that enforces it |
| ElevenLabs, "selective specialization" | Specialise only where domains diverge; every extra agent hop adds round-trip time | Specialise by department, but not as extra LLM hops |
| Voice-agent guides (LiveKit, Future AGI) | Handoffs add latency, can lose state, need tests at the seam | One call memory, no hand-over between agents |
| τ-bench (Yao et al., ICLR 2025) | Tool agents following policies succeed on < 50% of tasks; pass^8 < 25%: the same task fails on some tries | Policies that matter are code, not prompt; actions run through a deterministic executor; measure repeats, not one try |

## Decision

1. **The engine knows no department.** `app/agent/` (turn, protocol, prompt, policy, slots, checks, memory, search,
   capability registry, department registry) has no bank rule and no department name. It finds departments at
   start-up.
2. **A department is a package** `app/departments/<name>/` with a manifest (`DEPARTMENT = Department(...)`): its name,
   a one-line description the model reads, the capabilities it may use, the v1 team that takes a transfer, and
   optional hooks (a passage note, e.g. the FD tenure row). Its own capabilities live in the package. Capabilities used
   by several departments (`kb_search`, `verify`) live in `app/departments/common.py`.
3. **Its text is in content, mirrored by name:** `brain/content/departments/<name>/playbook.md`. Text stays apart from
   code because the bank approves it differently (product and compliance edit wording; engineers deploy code). The
   loader reads it as the locked prompt `dept_<name>`.
4. **Departments by product line, following the bank's tree (`research/domain-map.md`), whose teams are v1's
   transfer teams:**

   | Department | Product questions (KB) | Caller's own data (verified, slots) | Actions |
   |---|---|---|---|
   | `deposits` | savings, current, FD, RD, charges | accounts, FDs, transactions | none (read only) |
   | `cards` | debit and credit cards, fees, lounges, rewards | card status, bills | temporary / permanent block, unblock, channel controls (explicit yes) |
   | `loans` | loan products, rates, documents, EMI rules | loan, EMI, dues | none (read only) |
   | `digital` | AU 0101 app, net banking, UPI registration: how to | none | none |
   | `investments` | mutual funds, health and life insurance, 3-in-1 account (never advice) | none | none |
   | `general` | greetings, what the agent can do, branches, NRI, other products | none | none |

   From the tree, FRAUD (lost or stolen card, unknown debit, shared OTP), PAYMENTS, SALES, PRIORITY and complaints
   stay with v1 (fraud first, in code, before the model) until they move the same way. There is no "products" or
   "accounts" department any more: those were ADR 0040's labels, not branches of the bank.
5. **Scope is enforced in code.** A capability runs only if the department lists it. If the model files a turn under
   the wrong department but names a capability another enabled department owns, the turn is re-filed there (traced as
   `refiled`); access rules (verified, consent) are checked per capability either way.
6. **Actions use v1's executor, not new code.** `card_action` turns the model's arguments into v1's card request and
   calls `Journeys.action`: v1 asks "temporary or permanent", "which card", and the locked confirmation line; the
   caller's "yes" is read in code by v1's pending-question path, which runs the bank update with an idempotency key,
   reads the state back, writes the audit event and says the reference number. The model never executes, never
   confirms and never says that an action is done. Action results are spoken by code with no second LLM call.
7. **Kill switch per department or capability.** `AGENT_DISABLED=cards` sends a whole department back to v1;
   `AGENT_DISABLED=card_action` keeps card questions on Vaani but refuses the action. `AGENT_ENGINE=v1` turns Vaani off.
8. **Tests per department:** `tests/unit/brain/departments/` checks every department's manifest, playbook and
   capabilities; the integration test covers each department end to end.

9. **Review fixes (21 Dec, same day):**
   - *Lost card, one path.* Fraud words in code send most lost-card sentences to v1's fraud journey before the model
     (the list now covers Hinglish: "kho gaya", "kahin gir gaya", "card mil nahi raha", "can't find my card"). For the
     phrasings no list catches, `card_action` carries a `reason`; a capability can hand a request to v1 from its
     arguments (`Capability.hands_over`), so lost / stolen / not with me also ends in the same fraud journey.
   - *Search during the end-of-turn wait.* The voice engine's `prepare` (sent while Smart Turn decides the caller has
     finished) now starts Vaani's early search and the PII check on the words so far; the turn adopts both when its
     words are the same. With Vaani on, `prepare` no longer makes v1's understanding LLM call (unused by Vaani).
   - *Task stack.* A department lists the open questions it guards (`Department.guarded`; cards: the confirmation,
     which card, temporary or permanent). Left for a side question, the question is parked in call memory, the side
     question is answered, then code says "Now, back to your earlier request." and the same question again; the
     caller's yes then runs the action as before. "No" drops it; a parked request goes stale after 4 turns; at most 3.
   - *Cost and cache.* Call metrics (Speed & cost, cost per call) now count Vaani's LLM calls; before, they counted
     only v1's two steps, so Vaani turns showed no tokens and no cache share.

### What this is, in one line

A **single agent with department scopes** (one LLM call a turn, the department's rules and tools loaded into it), not
a multi-agent system (an orchestrator LLM that hands the turn to specialist LLMs). Each department is built, owned and
tested like a specialist; at run time there is one call and one memory.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Department packages, one engine, one call (chosen)** | Same latency as ADR 0040; a department is one folder + one playbook; per-department kill switch and tests; engine untouched when one is added | Two mirrored folders per department (code, content) |
| Orchestrator + specialist agents (multi-agent) | Familiar idea; each specialist's prompt is short | Two LLM calls on every turn (router, then specialist) = v1's latency again; state must cross between agents; seams need their own tests |
| Keep products / accounts / general | No change | One product line's rules split over two prompts; actions have no home; engine edited for each department |
| One folder holding code and text together | One place per department | Text and code are approved and released differently; breaks the content release system (ADR 0032) |
| Model-executed actions (native tool call that changes the card) | Fewer moving parts | The model would decide when an action is confirmed; τ-bench shows policy-following is not reliable enough for money and cards |

## Consequences

- **Easier:** a new department = `app/departments/<name>/__init__.py` + `content/departments/<name>/playbook.md` + its
  tests. Cards move off v1's understanding call: card requests take one call instead of two.
- **Harder:** the static prompt grows with each department, all of it cached. Measured 21 Dec: the system message is
  ~3,100 tokens, of which the 6 playbooks are ~1,000 (165 each on average; cards ~295). All 15 departments of the
  domain map would be ~5,000-6,000 tokens. See "Prompt size" below for when to split it.
- **Unchanged:** the voice layer, PII masking, search, slots, the figure check, the keypad code, v1's card executor,
  audit and the `/journeys` editor (the playbooks are locked prompts, as the `dept_*` prompts were).
- **Revisit when:** a department needs a multi-step procedure the playbook can't hold (then a code procedure inside the
  package), or one of the prompt-size triggers below fires.

## Prompt size: when to send only the current department's playbook (decided 21 Dec)

The first version of this ADR said "past ~8 departments". That was a guess made before measuring; it is replaced by
triggers that can be measured.

**Today: every enabled playbook is in the system message.** Reasons:
- it is small (table above) and cached, so it costs little time after the first call (on Bedrock only through the
  Responses API with a breakpoint, 22 Dec: ConverseStream never reused it across turns, see
  research/architecture-explained.md §6.2);
- on a topic switch (deposits -> cards) the model already has the new department's rules. With only the current
  playbook, a switch turn would either answer without the new rules or need a second LLM call with them (about half a
  second more), and bank callers switch topics often;
- the cache is shared by all callers, so splitting would not lose caching; that is not the reason to wait.

**Split into two tiers** (always: persona, core rules, capabilities, the one-line department list; then: only the
current department's playbook, its own cached block) **when any of these happens:**

| Trigger | How it is noticed |
|---|---|
| The system message passes ~6,000 tokens | `test_the_system_message_stays_within_its_budget` fails (tests/unit/brain/departments/test_departments.py) |
| Turns whose prompt is cached get slower on Bedrock | Speed & cost on `/calls`, the office A2 run |
| One department's rules show up in another's answers | Conversation packs and real-call reviews |

The playbook files and department packages do not change when this is done: only how `agent/prompt.py` puts the
prompt together, and the switch turn in `agent/turn.py`.

## Links

- ADR 0040, ADR 0032 (content releases), ADR 0035 (capabilities), ADR 0039 (tests)
- Code: `brain/app/agent/`, `brain/app/departments/`, `brain/content/departments/`
- Sources: decagon.ai/resources/from-sops-to-agent-operating-procedures, decagon.ai/modules/agent-architecture,
  elevenlabs.io/blog/selective-specialization-how-to-architect-agents-that-hold-up-in-production,
  futureagi.com/blog/multi-agent-voice-systems-2026, arxiv.org/abs/2406.12045 (τ-bench)
