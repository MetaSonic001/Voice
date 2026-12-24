# ADR-0003: Hybrid search (meaning + keywords), reranker only with a GPU, ONNX on a CPU

- **Status:** Accepted
- **Date:** 2026-11-03, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0004, 0029, the reranker part of 0031, and the tuning in 0046

## Context

Callers ask in English, Hindi and Hinglish about English documents. Search by meaning misses exact names ("Zenith+"); search by
keyword misses other languages. The office laptop and UAT have no GPU, and a reranker takes 13–37 s there.

## Decision

1. Two searches at the same time, 30 results each: **bge-m3** vectors and Postgres full-text (rare words count more).
2. **Merged by rank** (RRF, `RRF_K` 20, keyword weight 0.5). `hnsw.ef_search` is 200.
3. **`RERANK=auto`:** with a GPU, bge-reranker-v2-m3 orders the top 16 and 5 passages go to the model. Without one, the merged
   order is used and **6 passages** go. No extra LLM call either way.
4. **`SEARCH_RUNTIME=onnx` on a CPU:** the same embedding model in Microsoft's ONNX Runtime, 80 ms instead of 232 ms, with the
   same results.
5. The agent can search a second time with its own English words before it says it doesn't have something.

## Measured (no reranker, right passage in the first 6)

| Questions | Before tuning (23 Dec) | After |
|---|---|---|
| 79 golden | 91.1% | 93.7% |
| 74 about the website | 37.8% (pages not loaded) | 93.2% |

We tuned on these same questions, so expect a little less on real calls. The right passage came *first* less often on the
golden set (67.1% → 59.5%), because more pages now cover the same subject.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Hybrid + rank merge, reranker only on a GPU** | Catches names and meaning; same code everywhere | First passage less exact without a GPU |
| Vectors only / keywords only | Simple | Each misses a whole kind of question |
| A small CPU reranker (MiniLM) | Better first passage | About 900 ms; worse first 5; English only |
| An LLM reranking call | Good choice | 0.5–1.5 s more on each question |
| A quantised (int8) reranker | 1.8 times faster | Still about 11 s on a CPU; scores change |

## Consequences

- **Harder:** the model may lean on a near miss; the figure check still blocks invented numbers.
- **Revisit when:** a GPU is available (no code change), or search quality drops on a larger knowledge base.
