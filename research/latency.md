# Latency: budget, measurements, levers

The caller feels one number: **from when they stop talking to when they hear the answer**. Stages can overlap, so we
optimise the critical path, not each stage alone.

## 1. Budget (target P50 1.5 s)

| Stage | Industry starting target (Twilio) | Ours today (median) | Target |
|---|---|---|---|
| End of turn (Silero 0.2 s + Smart Turn) | — | ~410 ms | 400 ms |
| STT final words after speech end | 350 ms (500 max) | ~410 ms, overlaps the above | overlapped |
| LLM first token | 375 ms (750 max) | understanding ~1.07 s **+** answer ~1.18 s (partly hidden by the opener); spikes 8–9 s | **one call**, ~0.8 s |
| First sentence written | — | ~50 ms (350 tokens/s) | 50 ms |
| TTS first byte → ear | 100 ms (250 max) | ~440 ms (Pipecat), ~240 ms (built-in) | 250 ms |
| **Total** | ~0.8–1.2 s | **~2.2 s** (13 Dec, pick-1) | **~1.5 s** |

Twilio's numbers come from fast US-hosted models; ours run on Bedrock in Mumbai with a larger model, so 1.5 s is a
realistic target, not 0.8 s.

## 2. What is measured (office laptop, Bedrock GPT-5.6 Luna)

| Finding | Number | Meaning |
|---|---|---|
| Our wait vs Bedrock's own `latencyMs` | within 50–600 ms, 0 retries | Time is spent **inside Bedrock**, not in our code or network |
| Reasoning effort low / none / unset | all 1–4 s (medians 1.6 / 2.4 / 1.9 s) | No help; `minimal` is rejected |
| Tiny prompt vs real prompt | 0.6 s vs 1.1–4.4 s | Prompt size matters → smaller or fewer calls help |
| Prompt caching | no clear gain | GPT-5.6 caches a 1,024+ token stable prefix automatically; check `cache_read_tokens` |
| Writing speed | ~350 tokens/s, steady | A shorter JSON saves at most ~0.3 s |
| Wait before first token | 0.66–2.15 s, spikes 8–9 s in calls | The big problem |
| Embedding (CPU, 4 threads) | 190–260 ms | Fine; spikes came from thread contention (fixed: `SEARCH_THREADS`) |
| PII model | 0.04–0.36 s warm, 2.0–2.3 s first after idle | Fixed by keep-warm |
| Smart Turn model | ~200 ms on 1 thread | Try 2 threads (cost: CPU on the 2-core EKS node) |

## 3. Levers, in order of expected value

| # | Lever | Expected gain | Evidence | Status |
|---|---|---|---|---|
| 1 | **One LLM call for most turns** (search early, fact sheet ready, answer directly) | ~1 s on KB and own-data turns | Two serial calls today; plan §5.3 | Phase 3; L2 first |
| 2 | **Hedged request** after 1.8 s without a word | Cuts spikes **if** they are independent per request | AWS warns retries can add load during capacity problems; we send at most one extra copy, only on slow turns | Built 18 Dec; measure with L1 |
| 3 | Shorter, stable prompt top (for automatic caching) | 0.2–0.5 s | Tiny vs real prompt numbers | Phase 3 (`turn.md`) |
| 4 | Early search during speech | Hides search (~0.3 s) | Early understanding already works this way | Phase 3 |
| 5 | TTS first audio 440 → 250 ms | ~0.2 s | Built-in engine does 240 ms | V2 |
| 6 | A faster model for the one call | Unknown | Only if L2/L3 say Luna's wait is the floor | L3, only if needed |
| 7 | AWS capacity (provisioned throughput, latency-optimised mode) | Unknown | Latency-optimised inference is documented only for a few models in US regions; nothing found for GPT-5.6 Luna in Mumbai | Questions for AWS (below) |
| 8 | "Let me check" line when a capability is called | Feels faster, isn't | OpenAI and others use short preambles before tool calls | Phase 3 |

## 4. CPU (EKS node: m7i.xlarge, 2 real cores)

Models in the brain process: bge-m3 (query embedding), PII guard, Silero, Smart Turn. Rules:

- Document embeddings are computed at indexing time, never during a call (already so).
- Each model has a thread cap (`SEARCH_THREADS`, `PII_THREADS`; EKS 2 and 1). Libraries see the node's cores, not
  the pod's, so caps are required.
- Measure with several calls at once (the `load/` suite): P95 of embedding and Smart Turn under 3 and 5 concurrent
  calls, and `cpu_stall_ms` / `steal_ms` from the new logs. This decides how many calls one pod can take.
- ONNX runtime for bge-m3 (`SEARCH_RUNTIME=onnx`) gives the same vectors; compare speed on the office laptop once.
- GPU: not for UAT. For small models, a GPU's transfer and scheduling can erase the gain; compare cost per concurrent
  call before asking for one.

## 5. Questions for AWS (via AU's AWS contact)

1. Where is `in.openai.gpt-5.6-luna` actually served from, and is it on-demand capacity?
2. Is provisioned throughput or a latency-optimised mode available for this model in Mumbai?
3. What are our account's concurrency and tokens-per-minute limits, and what P95/P99 first-token time should we expect?
4. Which other `in.` models are tested as a fallback, and with what data-residency terms?

## 6. Sources

- Twilio, core latency in cascaded voice agents: https://www.twilio.com/en-us/blog/developers/best-practices/guide-core-latency-ai-voice-agents
- AWS, latency-optimised inference: https://docs.aws.amazon.com/bedrock/latest/userguide/latency-optimized-inference.html
- OpenAI voice agents guide: https://developers.openai.com/api/docs/guides/voice-agents
