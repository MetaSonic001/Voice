# Open decisions

Each has a recommendation. When the owner decides, record the answer here and move it into `plan.md`.

| Id | Question | Options | Recommendation | Why | Answer |
|---|---|---|---|---|---|
| **D1** | How are own-data replies written? | (a) templates as today; (b) LLM writes freely, checker after; (c) **LLM writes with slots, code fills every figure** | **(c)** | Natural wording and any question about the data, yet no number is ever typed by the LLM. Changes ADR 0024 §7 → new ADR 0040 | |
| **D2** | Do the caller's real figures go to Bedrock, or only slot names? | (a) slot names only; (b) values too, masked IDs | **(a) by default, (b) only for reasoning asks** ("can my balance cover the EMI?") | Data minimisation; Bedrock is in India but AU security should agree. Question for AU | |
| **D3** | The PM flow editor (`/journeys` flows, `flows.py`, ADR 0035) | keep / freeze then delete / replace | **Freeze now; delete the flow editor when balance and block move to v2; replace it in Phase 4b with a playbook editor** (plain-language guidance per department, capability switches that can only tighten, locked lines, a publish gate). See `pm-control.md` | Keeps the original motive (PM control, safe rollout) without scripting each step. Not a priority, so it comes after the core | |
| **D4** | The built-in voice engine (`brain/app/voice/`, ~1,900 lines) | keep as fallback / delete | **Delete in Phase 2**, after Pipecat passes the voice test on browser and phone | Double code; Pipecat is the default everywhere | |
| **D5** | Latency target | P50 1.5 s / 2.0 s | **P50 ≤ 1.5 s, P90 ≤ 2.5 s, none over 5 s** (caller stops → first audio of a real answer) | Reachable with one LLM call; sets a clear bar | |
| **D6** | Order of domains in Phase 3–4 | as in plan / other | **Products + account reads first**, then cards, fraud, complaints, handover, sales, basics | The most common calls and the clearest test of the new core | |
| **D7** | The 19 uncommitted files (18 Dec fixes) | commit / review first | **Review and commit in Phase 0** (owner's call; only on your word) | A clean base before the redesign | |
| **D8** | Who on AU's side answers the domain questions (`domain-map.md` §4) and the AWS questions (`latency.md` §5)? | — | Owner to name a contact | Phase 1 cannot finish without them; we start from the KB meanwhile | |
| **D9** | New ADR for the redesign | — | **ADR 0040**: one-call agent with slots, capability registry and task stack; supersedes ADR 0024 §7 and ADR 0035, amends ADR 0008 | Expensive to reverse (AGENTS.md rule) | |
