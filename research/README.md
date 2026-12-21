# research/: the plan and what it rests on

This folder holds the plan for the next version of the voice agent and the research behind it. It is the place to
come back to before building anything, so the work moves towards one goal instead of from bug to bug.

Started 18 Dec 2026. Planning stage: **no code changes have been made from this plan yet.**

## Files

| File | What it holds | Read when |
|---|---|---|
| [`vaani-explained.md`](vaani-explained.md) | **The whole story in one place (23 Dec):** v1 and its bottlenecks, every fix with its cause, the new method, every file, one turn step by step with what is sent, prompt sizes, the search in depth, every test and result, research adopted, hallucination risk, what is left | First, to understand Vaani |
| [`plan.md`](plan.md) | **The plan.** Goal, working rules (no double code, no stale files), target design, phases with exit conditions, and what we keep, change, move or delete | Always, first |
| [`architecture-explained.md`](architecture-explained.md) | **For the tech team:** a turn today vs in v2, what exists vs what is new, answers on search, context, memory, multi-agent, the Vaani folder | Before discussing the design |
| [`vaani-office-findings.md`](vaani-office-findings.md) | **What the office runs found (21-22 Dec) and what was changed:** each problem with its cause, fix and evidence; the Bedrock route decision; the search (retrieval) change in depth; speed | Before changing Vaani, search or the Bedrock route |
| [`baseline.md`](baseline.md) | Measured: vendor recordings, L1 hedging, smoke on Bedrock, AU's files | Before any target or speed claim |
| [`compliance.md`](compliance.md) | ZDR on Bedrock, existing controls, what v2 adds (kill switch, trace), RBI / DPDP mapping | Before UAT and any data-flow change |
| [`current-state.md`](current-state.md) | Where the code base stands on 18 Dec: sizes, engines, the last commits, the problems | Before changing a part |
| [`domain-map.md`](domain-map.md) | The bank, organised as departments → products → what callers ask. A draft, to be checked against AU's material | Phase 1, and before adding any capability |
| [`capabilities.md`](capabilities.md) | What the agent can actually do: the capability list, who may use each, and the call's state rules (free switch, priority interrupt, guarded step) | Phase 1 and 3 |
| [`voice-pipeline.md`](voice-pipeline.md) | Speech in and out: Silero vs Sarvam VAD, the pre-roll wrapper, Smart Turn, TTS streaming, barge-in | Before touching `pipecat_agent/` |
| [`latency.md`](latency.md) | The latency budget, what is measured, where the time goes, and each lever with its evidence | Before any speed change |
| [`industry-research.md`](industry-research.md) | How OpenAI, Twilio, Google (Gemini Live), Vapi, ElevenLabs, Sarvam, Sierra, Decagon and Rasa build voice agents, recent papers, and what we take or skip | When a design question comes up |
| [`pm-control.md`](pm-control.md) | Why `/journeys` was built, and the PM's control in v2 (playbooks, switches, publish gate) | Before any `/journeys` work |
| [`office-tests.md`](office-tests.md) | The few targeted tests to run on the office laptop, with their cost | Before each phase |
| [`scripts/`](scripts/) | Temporary measurement scripts for the office laptop; deleted when their phase has its numbers | When `office-tests.md` says so |
| [`decisions.md`](decisions.md) | Open decisions for the owner, each with a recommendation | Until all are answered |

## Rules for this folder

- Plain English, short sentences, tables for comparisons (same as the rest of the repo).
- Mark what is **measured**, what is **from a source** (with a link) and what is **a guess**.
- When a decision is made, move it from `decisions.md` into `plan.md` (and, if expensive to reverse, a new ADR in `adr/`).
- When a phase finishes, record it in `plan.md` (status line) and in `context/progress-tracker.md`.
- Nothing here is code. Code still follows `AGENTS.md`.
