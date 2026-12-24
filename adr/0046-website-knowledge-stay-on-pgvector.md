# ADR-0046: The bank's website joins the knowledge base; search stays on Postgres

- **Status:** Accepted; decision 1 superseded by ADR 0047 (the loader, its page rules and `seed/website/` are gone)
- **Date:** 2026-12-23
- **Deciders:** project owner

## Context

- The knowledge base had 13 documents. It could not answer on lockers, money abroad, NRI accounts, FASTag, government schemes
  or the current rates: 38 of 100 website questions found their passage in the first 6.
- The website was crawled for another project (`au-saarthi`, release `text-20261223-0912`): 3,742 pages, 44,571 passages.
- The owner asked whether Qdrant, Pinecone or GraphRAG would be better with a larger knowledge base.

## Decision

**1. 880 pages are added** (`python -m app.cli kb-website`), as normal documents: they show on `/kb`, and can be disabled or
rolled back. `scripts/build_website_kb.py` picks and cleans them. Left out: borrowers' and recovery agents' details, a page
with an employee's phone number, offers without a date, older copies of a rate card, forms, investor papers, and blogs except
the bank's articles on scams. The April rate card is switched off (rates changed on 16 Dec).
Their vectors ship in `brain/seed/website/`, so a laptop without a GPU loads them in one to two minutes.

**2. Search stays on Postgres + pgvector.** What made answers better was the search itself:

| Change | Why |
|---|---|
| Keyword search weighs rare words more | "FASTag" counts, "account" hardly does |
| Merge weights tuned (`RRF_K` 20, keyword 0.5) | Meaning search is stronger than keywords for Hindi |
| `hnsw.ef_search` 200 | The index then finds 99.8% of what an exact search finds (96.2% before) |
| The agent's second search uses its own English words for both searches | It used the vector of the caller's words, so it found the same wrong passages |
| A dated rate card replaces only undated rates it covers | The first rule also dropped passages the answer needed |

## Measured (owner's laptop, GPU, no reranker, as in the office; right passage in the first 6)

| Questions | Before | After |
|---|---|---|
| 79 golden | 91.1% | 93.7% |
| 74 on the website | 37.8% | 93.2% |
| 10 the first search missed, on the agent's second search | 40% | 100% |

First place on the golden set fell from 67.1% to 59.5%: there are now more pages on the same subject. The model reads six
passages, so the first six decide. The questions on the website and the second-search words were written by us and the
search was tuned on the same questions: expect a little less on real calls.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **pgvector (chosen)** | Already there; one database to secure, back up and audit; 6 ms a search; full-text beside it | Past a few million passages an own server is better |
| Qdrant | Fast at many millions of vectors; good filters | Same vectors, so the same answers: at most the 0.2% the index misses. One more server for the bank's security team |
| Pinecone | Nothing to run | A US cloud service: another data-residency approval |
| GraphRAG | Questions that join many documents | An LLM reads every document to build it, and more LLM work per question. Our callers ask for one fact from one page |

## Consequences

- **Easier:** ten departments have knowledge; a new crawl is one script and one command.
- **Harder / costs:** 9.3 MB more in the repository. Website pages age: a new crawl is needed when rates change.
- **Changing later:** the search takes a vector store object (`services/vectors.py`, chosen by `VECTOR_STORE`: `pgvector` or
  `numpy`). Qdrant would be a third one with the same few methods, filled from the stored passages (no new embedding).
  Passages, calls, audit and tickets stay in Postgres.
- **Revisit when:** more than about 2 million passages, or search above 50 ms p95.

## Links

ADR 0003, 0022, 0031; `brain/app/services/retrieval.py`, `website.py`; `tests/conversation/packs/website.yaml`, `topics.yaml`.
