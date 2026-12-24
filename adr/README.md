# Architecture Decision Records (ADRs)

An **ADR** is a short note on one important technical decision: the situation, what we chose, what else we looked at, and what
follows from it. `reference/PROJECT-GUIDE.md` explains *how* things work; these explain *why*.

## Index

| # | Decision | Status | Old numbers |
|---|---|---|---|
| [0001](0001-few-libraries-ports-and-adapters.md) | Our own small pipeline, few trusted libraries, everything outside behind a port | Accepted | 0002, 0007, 0009 |
| [0002](0002-one-postgres-no-redis-or-vector-database.md) | One Postgres with pgvector; no vector database, Redis or Kafka for now | Accepted | 0003, 0021, 0022 |
| [0003](0003-hybrid-search-reranker-only-on-gpu.md) | Hybrid search (meaning + keywords), reranker only with a GPU, ONNX on a CPU | Accepted | 0004, 0029, 0046 |
| [0004](0004-knowledge-base-any-files-checked-first.md) | The knowledge base takes any files: check, decide, start, review | Accepted | 0005, 0018, 0047 |
| [0005](0005-llm-understands-code-decides-grounded-answers.md) | The LLM understands and phrases; code decides, and checks every sentence | Accepted | 0006, 0008, 0023, 0024 |
| [0006](0006-one-agent-one-call-departments-as-packages.md) | One agent, one LLM call per turn, departments as packages | Accepted | 0017, 0040, 0041, 0044, 0045 |
| [0007](0007-verification-and-card-changes.md) | Keypad code for verification; only code's own clear "yes" can change a card | Accepted | 0010, 0016, 0042, 0043 |
| [0008](0008-customer-data-protection.md) | Customer data: India-only stateless LLM calls, masking, token at the bank, tamper-evident audit | Accepted | 0014, 0015, 0025, 0026, 0027 |
| [0009](0009-voice-engine-pipecat-in-the-brain.md) | Speech → text → speech, with Pipecat inside the brain process | Accepted | 0011, 0012, 0013, 0034, 0036, 0038 |
| [0010](0010-phone-gateway-livekit-sip.md) | Phone calls come in through our own LiveKit SIP gateway | Proposed | 0037 |
| [0011](0011-content-releases-and-journeys.md) | Wording, prompts and journeys live in one catalogue, changed through releases | Accepted | 0032, 0033, 0035 |
| [0012](0012-tests-in-one-place-and-call-review.md) | One test folder with cost limits, and a review after every call | Accepted | 0019, 0020, 0039 |
| [0013](0013-uat-on-eks-one-cpu-node.md) | UAT on AWS EKS: one CPU node, no GPU | Accepted | 0028, 0030, 0031 |

**On 24 Dec 2026 the 44 older ADRs were merged into these 13 and numbered again from 0001** (the owner asked for fewer). Each one says
what is true today, with the options that were dropped and why. The full older texts are in git at commit `3556c23`. Every
reference in the code and documents now uses the new numbers, except the comments in the database migrations (those files are
never edited) and the messages of older commits: use the "Old numbers" column for them. Old 0001 ("write ADRs") is this page.

## How we use them

- **When to write one:** a choice that is expensive to reverse, or that someone will later ask "why?" about. Not for small choices.
- **One topic per file, kept short.** If a decision changes, update that topic's file: change the decision, move the old choice to
  "Options considered" with the reason it was dropped, and add the date. A new file is only for a new topic.
- **Status:** Proposed (not agreed or not proven yet) or Accepted (the code follows it).
- **Template:** [`template.md`](template.md).
