# ADR-0001: Our own small pipeline, few trusted libraries, everything outside behind a port

- **Status:** Accepted
- **Date:** 2026-11-03, updated 2026-12-24
- **Deciders:** project owner (manager's rule: few, bank-approvable dependencies)
- **Was:** 0002, 0007, 0009

## Context

Every dependency must pass the bank's security review. We need checks on every sentence while the answer streams, which
frameworks don't give. We have no access to AU's systems yet, and the production LLM and speech vendors could change.

## Decision

1. The conversation, search and checks are our own plain code. Building blocks are well known: FastAPI, psycopg + pgvector,
   pdfplumber, PyTorch / ONNX Runtime, httpx, boto3, Next.js + shadcn. The voice layer is Pipecat ([0009](0009-voice-engine-pipecat-in-the-brain.md)).
   Standard library first; each new dependency needs a written reason.
2. Everything outside sits behind a **port** (`app/ports.py`): LLM, speech, bank, service desk, embedder, reranker, files.
   The **adapter** is chosen in settings and wired only in `app/container.py`.
3. **The LLM is GPT-5.6 Luna on AWS Bedrock.** Changing it is a setting plus the same test packs, not a rewrite.
4. **The bank is a mock service** with one router per bank system: its own ids, injected failures, idempotency keys, signed
   customer tokens. The brain calls it over HTTP, as it will call AU's APIs. The given workbook is never changed.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Own code, few libraries, ports** | Small to review; full control; parts can be swapped | We maintain the code |
| LangChain, LlamaIndex, LangGraph | Fast to start | Many packages; hides the control flow; hard to check each sentence |
| Docling for parsing | Handles odd layouts | 103 packages; lost about 5% of the rates PDF in a test |
| Eight mock microservices | Most realistic | Heavy on a laptop, no gain |
| Read the workbook directly | No work | Too little data; no actions or failures |

## Consequences

- **Easier:** security review, debugging, offline tests with fakes.
- **Harder:** going live means writing AU's adapters and testing them again; we don't promise zero changes above them.
- **Revisit when:** AU shares its API catalogue or a sandbox.
