# ADR-0002: One Postgres with pgvector; no vector database, Redis or Kafka for now

- **Status:** Accepted
- **Date:** 2026-11-03, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0003, 0021, 0022, and decision 2 of 0046

## Context

We store documents, vectors, keyword indexes, calls, the audit chain, tickets, jobs, content releases and the mock bank. The
bank already runs and approves Postgres. The knowledge base may grow from thousands to 100,000 passages or more.

## Decision

1. **PostgreSQL + pgvector holds everything:** vectors (HNSW index), keywords (full-text), and all other tables. Docker on a
   laptop, RDS on AWS.
2. **No separate vector database.** The search takes a store object (`services/vectors.py`), so another one could be added
   without embedding again.
3. **No Redis yet.** One brain copy runs. Before a second copy runs, these must leave its memory: live call sessions, keypad-code
   attempts, rate limits, desk updates (Redis), and the signing secrets (Secrets Manager).
4. **Kafka only if AU already has one** to publish call events to. Never our own.

## Measured

| What | Result |
|---|---|
| 100,000 made-up passages, index in memory / not in memory | 45 ms / 303 ms (median) |
| Keyword search that matches any word, same set | 2.6–6.4 s: too slow at that size. Matching all words: 13 ms |
| Today's knowledge base, one vector search | 6 ms |

So at scale: the index must fit in memory, and the keyword query must be limited to the rarer words.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Postgres + pgvector** | One system to secure, back up and audit | Past a few million passages, a server of its own is better |
| Qdrant, Milvus | Fast at many millions | Same vectors, so the same answers; one more server to approve |
| Pinecone | Nothing to run | A cloud outside our account: a data-residency approval |
| GraphRAG | Joins many documents | An LLM reads every document; our callers ask for one fact from one page |
| Redis or Kafka now | Ready for scale | No benefit with one brain copy |

## Consequences

- **Easier:** one backup, one access model.
- **Harder:** only one brain copy can run until point 3 is done.
- **Revisit when:** about 2 million passages, search above 50 ms at p95, or a second brain copy.
