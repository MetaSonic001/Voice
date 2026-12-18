# The product manager's control in v2

## 1. Why `/journeys` was built (ADR 0032, ADR 0035)

| Motive | What was built |
|---|---|
| The PM owns what the agent says, without a developer | 307 sentences in `catalog.json`, edited on `/journeys`; Hindi/Hinglish drafted once by the LLM; code checks (placeholders, no new figures, no OTP request) |
| Changes go out safely | Releases in Postgres, canary on 1–50% of calls, compare main vs canary, one-click rollback |
| The PM sees and changes **when** each sentence is said | Authored flows (say / ask / use / branch …) over code capabilities; shadow → live modes |
| The PM can try a change before publishing | "Test the draft", saved tests, a publish gate (validator + critical tests) |
| The PM can see why something was said | Sentence ids and flow steps on each trace |
| The PM can ask for missing building blocks | Capability requests, AI copilot that suggests changes |

The motive is right and still holds: **business control, safe rollout, proof before publishing.** What does not fit
v2 is the *means*: a flow graph scripts the conversation step by step, and that is the rigidity we are removing.

## 2. What others give their business users

| Platform | What business users edit | How it is made safe |
|---|---|---|
| Decagon (AOPs) | Procedures in plain language, compiled into agent logic; engineers own the code tools | Simulations: AI callers with personas, pass/fail per expected behaviour, scheduled to catch drift |
| Sierra (Journeys, Agent Studio) | Journeys built visually; simulations next to them | Changes must pass simulations before publishing; staging → production with rollback |
| ElevenLabs, Vapi | Prompt per agent / sub-agent, tools, KB | Test calls, versions |
| Rasa CALM | Flows and responses; an LLM picks commands | Tests per flow |

The common shape: **business users write what to do in plain words and set switches; code owns the tools and the
limits; simulated conversations gate every release.**

## 3. Proposal: from "script editor" to "playbook editor"

The PM controls *what the agent should do and must never do*, not each sentence and branch. All of it lives in the
content files that v2 already splits per department (plan §4.5), so it costs little extra.

| PM control | Example | Limits set by code |
|---|---|---|
| **Playbook per department**: plain-language guidance loaded into that department's rules | "For a lost card, block first, then offer a replacement. Always give the ticket number." | Length cap; checked for figures, OTP/PIN requests, links; can't grant permissions |
| **Capability switches** | Turn card unblock off; send all loan foreclosure asks to a person | Can only make things **stricter**: can't switch on an action code keeps for people only, can't skip verification or the "yes" |
| **Locked lines** (legal, consent, OTP prompts, handover, recording notice) | Edit the consent wording | Today's sentence checks (kept) |
| **Settings** | Departments, hours, turnaround days, which team gets which problem | As today |
| **Style** | Tone, how long answers may be, greeting | Bounded choices, not free prompts |
| **Knowledge** | Upload KB documents (`/kb`), update the **rate table** | Rates checked for format; old version kept |
| **Words** | Pronunciation, STT key terms (product names) | As today |
| **Tests** | Add conversations to the set ("Add a test" on `/testing`) | Becomes part of the publish gate |
| **Release** | Draft → test → canary → all, rollback | Unchanged from ADR 0032 |
| **Why it was said** | Per turn: playbook line, capability, slots, locked line | Recorded on the trace |

### Publish gate

Before a draft goes to a canary: run that department's conversations from the set (about 15–25) against the draft, in
replay where possible. Live runs cost money, about 2 Bedrock requests per turn, so the gate runs **only the changed
department** and is capped. Result and cost stored with the release (as ADR 0035 does now).

## 4. What happens to today's PM code

| Keep | Change | Delete |
|---|---|---|
| `releases.py` (releases, canary, rollback), sentence checks, `content-export`, draft testing, copilot (re-aimed at playbooks), `/testing` "Add a test" | `/journeys` page: domains → departments; tabs: Playbook, Switches, Locked lines, Settings, Tests, Releases | The flow editor and engine (`flows.py`, `flowtests.py`, flow validator, custom intents, PM responses `pm.*`, phrases with rules), in the same change as the balance and block domains move to v2 |

## 5. Is it needed now?

**No.** The owner said PM tooling is not a priority. It is also cheap to add **after** the v2 core works, because the
content will already be split by department. So:

- Phases 0–4: no PM work. The existing sentence editor and releases keep working for locked lines.
- **Phase 4b** (after the last domain moves): playbooks, switches and the publish gate on `/journeys`. Estimated about
  one week, mostly UI.
- If the PM needs something before then, the switches alone (a settings file) are a day's work.

## 6. Sources

- Decagon, from SOPs to Agent Operating Procedures: https://decagon.ai/resources/from-sops-to-agent-operating-procedures
- Decagon simulations: https://decagon.ai/blog/decagon-simulations
- Sierra, simulations: https://sierra.ai/blog/simulations-the-secret-behind-every-great-agent
- Procedures vs AOPs vs Journeys (Fin, a competitor's view): https://fin.ai/learn/ai-agent-procedures-aops-journeys
