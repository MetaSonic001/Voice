# Security, risk and compliance in v2

What exists, what v2 adds, and what is AU's job. Not legal advice: AU's compliance team decides what applies.

## 1. Zero data retention (ZDR) on Bedrock

**ZDR is not a request setting; it is an AWS account (or project) setting, per Region.** Nothing in our code can turn
it on per call. From AWS's data retention page (read 20 Dec 2026):

| Mode | Meaning |
|---|---|
| `none` | Zero data retention: nothing stored, nothing shared with the model provider (except automated CSAM flags) |
| `default` | The model's own policy: "AWS may retain your inputs and outputs for abuse detection" |
| `aws_review` | AWS may retain for automated or human review |
| `inherit` | No setting at this level; the next level decides. **New accounts start here** |

- It is set **per Region**. Our model `in.openai.gpt-5.6-luna` is an India cross-Region profile that routes between
  **ap-south-1 (Mumbai) and ap-south-2 (Hyderabad)**, so set both.
- It covers the `bedrock-runtime` endpoint's InvokeModel and Converse APIs (we use ConverseStream; the page does not
  name it separately: ask AWS to confirm).
- Some models need retention and are refused under `none` (a `ValidationException`) unless the account opts in to
  OpenAI's ZDR program (preview). If Luna refuses calls after the switch, that opt-in is needed.
- Invocation logging is a separate feature and is off unless someone turned it on; check it too.

**Who does what:**

| Step | Who | Command |
|---|---|---|
| Check | AU's AWS admin (our Bedrock API key cannot call these) | `aws bedrock get-account-data-retention --region ap-south-1` and `--region ap-south-2` |
| Set | AU's AWS admin | `aws bedrock put-account-data-retention --mode none --region ap-south-1` (and ap-south-2) |
| Lock it | AU's AWS admin | An SCP on `bedrock:DataRetentionMode` = `none` (AWS gives an example) |
| Check logging is off | AU's AWS admin | `aws bedrock get-model-invocation-logging-configuration --region ap-south-1` |
| Prove it on every start | Us (new, small) | The brain reads the mode at start-up where its role allows; logs and alerts if it is not `none`; `/health` shows it |

## 2. What exists today (kept)

| Control | Where |
|---|---|
| OTP and PIN keypad-only; never STT, LLM or logs | voice layer, `auth.py` |
| PII masking before the LLM, logs, traces (regex + PII model) | `privacy.py`, PII guard |
| Data only after verification; actions only after an explicit yes | routing code (moves to the policy module) |
| People-only list (FD closure, payments, limits, address/mobile, refunds) | journeys (moves to the capability registry) |
| Figure check on answers | `numbers.py` |
| Tamper-evident audit chain, encrypted recordings, call record files | `audit.py`, `recordings.py`, `callrecords.py` |
| Session tokens, origin checks, live-call limit | `api/deps.py`, config |
| Red team: attacks pack (17 attacks, 3 languages, OWASP LLM ids) and an adaptive red-team suite (7 campaigns) | `tests/conversation/`, `tests/` redteam |
| Post-call judge and review, alerts, Speed & cost per call | `review.py`, `/calls`, `/alerts` |

## 3. What v2 adds

| Addition | Why | Size |
|---|---|---|
| **Kill switch**: one setting or `/ops` toggle; when off, the agent greets, says it will connect a person, and hands over (or books a callback) | Stop the AI at once without stopping the phone line. None exists today | Small |
| **Per-capability switches** that can only restrict | Turn off one action (e.g. unblock) without a deploy | Small |
| **Capability security model (D11)**: the LLM can only propose registered capabilities; strict argument schemas; code checks verification, consent, task state; the bank re-validates; the result is checked before speaking | The model is never the authority | Core of Phase 3 |
| **Outcome rules (D12)**: success / failed / pending / unknown are never merged; timeouts never reported as success | Banking honesty | Core |
| **Full trace per turn (D13)**: release, prompt and model versions, auth state, task state, capability proposed vs run, redacted arguments, bank result, sources, slots, the exact text sent to TTS, stage times and errors | "Why did it say my card was blocked?" must be answerable | Medium (most fields exist) |
| **ZDR start-up check** | §1 | Small |
| **Model pinning**: the exact model id and settings in each release | Reproducibility | Small |
| **Release gates**: conversation set + attacks pack must pass before a release goes live | Evals as a gate, not a report | Uses the existing framework |
| **Language parity**: the set is scored per language (English, Hindi, Hinglish) | Fairness across languages | Data |

## 4. Regulation to map (AU's compliance team leads; we supply evidence)

| Source | What it asks for (in short) | Our evidence |
|---|---|---|
| RBI FREE-AI framework (13 Aug 2025): 7 principles, 26 recommendations | Board-approved AI policy (AU's job); governance, testing, explainability, human oversight, incident reporting (an AI incident form is in the report), security and resilience | Trace (D13), test runs and red team records, handover, alerts, kill switch, model and release versions |
| DPDP Act 2023 and its Rules | Notice and purpose, data minimisation, retention limits, breach reporting | Recording notice line, D2 (no raw values to the LLM by default), retention settings, ZDR, masking |
| RBI rules on customer service, grievances, fraud reporting, outsourcing and IT | Escalation, complaint handling and timelines, fraud steps, vendor (AWS, Sarvam) oversight | Ticket and handover capabilities, fraud first rule, data flow diagram for AU's review |

Not checked line by line: the full FREE-AI report and the RBI master directions. Before UAT, a compliance review with
AU should go through them against this table.
