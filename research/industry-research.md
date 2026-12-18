# How others build voice agents, and what we take

Researched 17–18 Dec 2026. "Take" means it is in `plan.md`; "skip" says why not.

## 1. Two architectures

| | Speech-to-speech (GPT Live / OpenAI Realtime, Gemini Live) | Chained / cascaded (STT → LLM → TTS) |
|---|---|---|
| Latency | Lowest; one model hears and speaks | Sum of stages; each can stream |
| Control | Less: hard to check every sentence before it is spoken | Full: transcripts, checks, audit at every step |
| Indian languages | Depends on the model; no Sarvam-grade Hinglish | Sarvam STT/TTS built for it |
| Fit for a bank | OpenAI's own guide points support and approval-heavy flows that need durable transcripts to the chained design | **Ours** |

**Take:** stay chained. **Borrow** from the speech-to-speech systems their turn-taking ideas (prefix padding,
semantic end of turn, sensitivity settings, "don't answer irrelevant audio").

## 2. Platform by platform

| Who | How they build it | Take | Skip |
|---|---|---|---|
| **OpenAI** (Agents SDK, Realtime) | One agent = instructions + tools + guardrails; handoffs between agents; VAD with `prefix_padding_ms` and `semantic_vad` (eagerness); confirm before account changes; output guardrails | Tools + code guardrails; prefix padding (we have it); a short preamble before slow tools | Multi-agent handoffs (one agent with departments is enough) |
| **Twilio** (ConversationRelay) | Twilio runs STT/TTS and turn detection (Deepgram Flux), your server streams tokens back; per-stage latency targets; interruption sensitivity; track interruption rate | The latency budget; tracking interruptions as a quality signal; stream tokens | Their hosted relay (we have Pipecat + Sarvam) |
| **Google** (Gemini Live) | Native audio; VAD with start/end sensitivity, `prefix_padding_ms`, `silence_duration_ms`; manual activity start/end; "proactive audio" (ignore irrelevant speech); function calls are blocking on newer models | Ignore irrelevant speech (we do: quiet gate, backchannels); manual turn control (we do) | Native audio model (language and control) |
| **Vapi** | Assistant = one prompt + tools + structured outputs; "Squads" of assistants; their node-based Workflows were deprecated in favour of this | One prompt + tools; **evidence that rigid node graphs lose** | — |
| **ElevenLabs** (Agents) | Agent + KB + tools; workflows of sub-agent nodes, each with its own prompt, tools and KB | Department-scoped rules loaded only when needed | Full node workflows |
| **Sarvam** (Samvaad) | STT → LLM → TTS for Indian languages; tools called mid-call; compliance guardrails; fetch data before speaking | Fetch before speaking (fact sheet); Indic number and date formatting in code | — |
| **Sierra** | Goals + deterministic guardrails; account tools unavailable until authenticated; supervisor checks | Tools hidden until verified; a checker before speaking | — |
| **Decagon** (AOPs) | Procedures written in natural language, backed by code tools | Capability descriptions in plain words for the LLM | PM-authored procedures (not a priority) |
| **Salesforce Agentforce** (Agent Script) | Deterministic logic mixed with prompt instructions | Code for the must-happen steps, LLM for the rest | — |
| **Rasa CALM** | Business flows in code + an LLM "command generator" (start flow, set slot, correct, cancel) + optional rephraser of fixed lines | **Dialogue acts** (correct, cancel, switch) and the task stack; locked lines that the LLM may rephrase only where allowed | The full Rasa stack |
| **LangGraph** | Graph runtime for LLM workflows with checkpoints | — | Too heavy for one short call; new dependency; plan §5.1 |

## 3. Research papers worth knowing

| Paper | Idea | What we take |
|---|---|---|
| Heard Enough to Act: Early Tool Calling in Spoken Dialogue (arXiv 2610.34653) | Call tools as soon as the request is actionable, before the turn ends; ~1.8–2.0 s lead | Early search and early reads (safe: no speaking before the turn ends) |
| Endpoint anticipation (arXiv 2606.13450) | Predict the end of the turn up to ~2.5 s early | Watch; Smart Turn + early understanding cover most of it |
| Speculative end-turn detector (arXiv 2503.23439) | Tell a finished turn from a hesitation | Same job as Smart Turn v3 |
| Discourse-aware dual-track streaming (arXiv 2602.23266) | Start answering early, keep it coherent; 19–51% less latency | The "let me check" preamble, short first clause |
| RelayS2S (arXiv 2603.23346), SpecSpeak (NeurIPS 2026) | A fast model drafts the first words, a slower one continues or corrects | Not now: risky for a bank (a drafted first sentence could be wrong) |

## 4. The common pattern

Every serious platform converges on: **one capable model per turn, tools for data and actions, code-owned guardrails
and policy, streaming everywhere, and semantic turn detection.** None of them write most replies as templates, and the
ones that tried rigid node graphs (Vapi Workflows) moved away. That is the direction of `plan.md`.

## 5. Sources

- OpenAI voice agents: https://developers.openai.com/api/docs/guides/voice-agents
- OpenAI Realtime VAD: https://developers.openai.com/api/docs/guides/realtime-vad
- Twilio cascaded latency: https://www.twilio.com/en-us/blog/developers/best-practices/guide-core-latency-ai-voice-agents
- Twilio ConversationRelay best practices: https://www.twilio.com/docs/voice/conversationrelay/best-practices
- Twilio interruptions: https://www.twilio.com/en-us/blog/insights/ai-voice-agent-interruption-handling
- Gemini Live capabilities: https://ai.google.dev/gemini-api/docs/live-api/capabilities
- Early tool calling: https://arxiv.org/pdf/2610.34653
- Endpoint anticipation: https://arxiv.org/html/2606.13450
- Speculative end-turn detector: https://arxiv.org/abs/2503.23439
- Dual-track streaming: https://arxiv.org/pdf/2602.23266
- RelayS2S: https://arxiv.org/html/2603.23346v1
- Vapi, ElevenLabs, Sarvam, Sierra, Decagon, Agentforce, Rasa: from the 17 Dec research in chat (product docs); recheck
  before quoting any detail outside this folder.
