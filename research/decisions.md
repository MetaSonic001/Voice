# Decisions

All answered by the owner on 20 Dec 2026 unless marked open. The plan follows them.

| Id | Question | Decision | Notes |
|---|---|---|---|
| **D1** | How are own-data replies written? | **LLM writes text, code fills typed slots** | The LLM outputs pieces (`text` / `slot`), not a sentence with placeholders replaced by string search. Code checks each slot: exists in the trusted result; belongs to this customer, account or card and this task; allowed in the current auth state; formatted right (₹, lakh/crore, dates). The LLM cannot invent a slot. Applies to **every customer-specific fact**: figures, dates, statuses, card or account references, action results |
| **D2** | What customer data goes to Bedrock? | **Slot ids and derived, minimal facts by default** | Code computes (e.g. `balance_covers_emi: false`, shortfall as a slot). Raw values only for an approved use case, after AU security approves that data flow (Bedrock in India alone does not settle it) |
| **D3** | PM flow editor | **Freeze and ignore; don't delete now** | Build playbooks later (Phase 4b). Remove a journey part only if it interferes with the new core. Deterministic workflows for sensitive actions stay in code regardless |
| **D4** | Built-in voice engine | **Keep as reference and fallback** | Delete only after Pipecat is proven better on all of: phone calls through the real SIP path, browser calls, barge-in, silence and timeouts, STT and TTS failures, caller hang-up during a capability, transfers and handovers, concurrent calls, recovery from service failures, logs and trace ids, and no hidden dependency on `brain/app/voice/` |
| **D5** | Latency target | **P50 ≤ 1.5 s, P90 ≤ 2.5 s, none over 5 s** | Clock starts when the voice pipeline's end-of-turn fires; stops at the first audible audio of the real answer (a bridge or filler does not count). Reported per stage (STT, search, LLM, capability, TTS), per language and per call type, on concurrent calls, not only single tests. A requirement to validate under load, not a guarantee of the design. Also tracked separately: time to first audio of any kind |
| **D6** | Domain order | **Two domains first: products and account reads** | Then branch out to the others |
| **D7** | Uncommitted work | Done (owner committed and pushed, `f1f22ba`) | Re-analysed in `current-state.md` |
| **D8** | AU contacts and official lists | **POC: we assume** | Servicing list, call reasons, legal lines, fraud steps are our assumptions until AU validates the POC. Bedrock: `in.` profile, Mumbai, on-demand, no special capacity, no limits known, no fallback model chosen |
| **D9** | ADR 0040 | **Write it before the expensive changes** | Phase 0 |
| **D10** | Who owns the task state? | **Code** | The LLM interprets and proposes; the runtime decides pause, resume, cancel, priority. The status of a banking operation never lives only in the conversation text |
| **D11** | How are capabilities protected? | **Registered capabilities only, strict schemas, policy checks in code, backend re-validates, results checked before speaking** | A PM switch can only restrict, never grant |
| **D12** | When the agent doesn't know | **Explicit outcomes** | KB has no answer → "I can't confirm that"; bank timeout → never claim success; unknown status → say it is unconfirmed; asks for a person → handover; auth fails → nothing protected; sources conflict → precedence (D15) or escalate; LLM output fails checks → safe fallback line. Action results are success / failed / pending / unknown, never merged |
| **D13** | What is recorded per turn | **Enough to answer "why did it say that?"** | Release, playbook, prompt and model versions; auth state; task state; capability proposed and run; redacted arguments; bank result; sources; slots; exact text sent to TTS; what was actually played; stage times and errors |
| **D14** | Language and voice behaviour | **Separate configuration from business rules** | Detection and preference, when to switch, STT uncertainty, pronunciation of AU, products, amounts and dates |
| **D15** | Source of truth | **Live bank > approved structured tables > approved documents > LLM general knowledge (explanations only)** | Conflicts are settled by this order in code, never by the LLM |
| D16 | ZDR on Bedrock | **Required** | Account setting per Region (ap-south-1 and ap-south-2), set by AU's AWS admin; we add a start-up check. `compliance.md` §1. **Open:** whether Luna needs the OpenAI ZDR opt-in |
| D17 | Where to build | **New folder: `vaani` git worktree, own containers and database, run one stack at a time on the office laptop** | `architecture-explained.md` §5 |
| D18 | Multi-agent vs scoped agent | **Departments as specialists, run as scopes of one call** | Same specialisation, one LLM hop on most turns instead of two. `architecture-explained.md` §4.5 |
| D19 | Search on every turn? | **Code gate starts early search when likely needed; the LLM can search again** | `architecture-explained.md` §4.1 |
