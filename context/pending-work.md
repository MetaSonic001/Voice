# Pending work (25 Nov 2026)

What is left, in three lists. Tick items here and log them in `progress-tracker.md`. The detail is in
`reference/PROJECT-GUIDE.md` §26 (going live) and the ADRs.

## A. Company laptop (development and checks)

| # | Item | Why |
|---|---|---|
| A1 | Run `pytest`, then the smoke set on Bedrock Luna (`python -m tests run conversation --set mode=live`), then the regression pack | No real-LLM numbers on Bedrock yet; nothing may get worse (last: 19/24 on the test LLM, 17 Nov) |
| A2 | Measure first-audio latency (each call's **Speed & cost** tab on `/calls`); try `ANSWER_REASONING_EFFORT=none` | Only one measurement exists (12 Nov, the test LLM) |
| A3 | Watch `MIN_DENSE_SCORE` on real Hindi / Hinglish calls (`/calls`: "closest passage by meaning") | Checked offline 25 Nov (0.35 never refuses a golden question); confirm on live calls |
| A4 | Optional: `SEARCH_RUNTIME=onnx` for a faster query embedding on the CPU | ~3x faster embedding (ADR 0003); check it on `/calls` → Speed & cost |
| A5 | Build the UAT `SEARCH_MODELS=embed` images before ECR | Local CPU development images now built; Linux UI production compilation passes. UAT model-bundled image and full live-stack startup remain separate checks. |
| A6 | Live voice checks: a pause mid-sentence, a stop word while the agent speaks, the opener | Fixed in code, not heard live |
| A7 | Known bug: an English turn answered in Hinglish after a Hindi turn | Fixed in code 23 Nov (`reply_language`); confirm live |
| A11 | On Bedrock: pack `departments` (cap 55), then `topics` (cap 40), `replies` (cap 45), `smoke` (cap 60); the free speed check; four live calls | The prompt, the knowledge base and the engine changed (ADR 0003, 0007); **not measured on the real model or live** |
| A13 | Compare `AGENT_REASONING_EFFORT` `low` and `none` on the `departments` pack, live, once each | Most of the wait for the first word is the model thinking (call 3fb137b3). `none` is faster; whether it stays as accurate is **not measured** |
| A16 | Read only the bank data a request needs (ADR 0008, item 6): today a verified turn makes about 16 mock-bank reads | Data minimisation, and speed with a real bank API. Needed before AU's real APIs |
| A14 | Decide on hedging (`LLM_HEDGE_AFTER_MS`) after A13 | In the demo call it sent a second copy on 7 of 8 turns and won once: cost, almost no gain |
| A15 | Background speech taken as the caller while the agent is silent (-41 to -58 dBFS; the caller -20 to -30) | A loudness limit could also drop a quiet caller: needs real recordings first |
| A12 | A new website crawl whenever AU changes rates: drop the ZIP or folder on `/kb` (changed pages become new versions) | Rates on the site changed on 16 Dec; ours are from the crawl of 23 Dec |
| A8 | Open product questions | Tracker, "Open questions" |
| A9 | Verify live hot reload in Docker when permitted | Linux production UI compilation and TypeScript now pass with the AU certificate. Isolated live-reload check was declined. |
| A10 | AU-owned hidden holdout and repeated fresh critical cases | Zero observed unauthorised disclosures/harmful actions required in agreed suite; report size/failures. Replay and four public examples are insufficient. |

## B. UAT on AWS EKS (with AU's infra team)

| # | Item | Notes |
|---|---|---|
| B1 | Infra creates: ECR `au-voice`, EKS + 1 `m7i.xlarge` node and the add-ons, RDS, S3, secret `au/brain`, the IAM role, domain + certificate | `deploy/README.md` §1 |
| B2 | Run the three database SQL files; put `DATABASE_URL` in the secret | Includes additive session migration 014; `deploy/README.md` §2 |
| B3 | Build and push `brain-<v>` (`SEARCH_MODELS=embed`) and `ui-<v>`; fill in the placeholders in `deploy/eks/*.yaml`; apply | §3–4 |
| B4 | First deploy checks: start-up time, memory used (requests 6 Gi), that a live call survives a deploy within the 300 s grace, logs in CloudWatch | Not verified anywhere yet |
| B5 | CloudWatch metric filter + alarm on `alert` log lines | AWS setup only |
| B6 | Have AU confirm and restrict the internal ALB network path to approved synthetic-data UAT users | Network boundary only; no per-user identity or RBAC. Add staff SSO/roles before pilot or real customer data. |

## C. Before production

| # | Item | Why |
|---|---|---|
| C1 | One keypad-code secret, auth coordination and rate limits shared by all brain copies | Same-session locks now protect the one-process UAT deployment only; needed before 2+ copies (ADR 0002). |
| C2 | Cisco telephony: media gateway **built** (`gateway/`, ADR 0010; audio in and out, keypad digits). Left: first softphone and CUBE test, transfer back with call variables (SIP REFER) | Needs AU's Cisco details (`gateway/README.md`) |
| C3 | Sarvam STT as a live stream (and WebSocket TTS) | Today each utterance is uploaded after it ends (adds delay) |
| C4 | Tune voice detection and turn-taking on 8 kHz phone audio | Browser tests use 16 kHz |
| C5 | Real AU bank adapter with selective reads (ADR 0008) | Replaces the mock bank |
| C6 | Hand-over to AU's agents through Cisco; staff SSO with roles, then row-level security (ADR 0008) | |
| C7 | After-call work in the `jobs` table; bigger thread and Bedrock pools; each copy's share of vendor limits | PROJECT-GUIDE §26.6 |
| C8 | A GPU for the reranker (GPU node or `SEARCH_PROVIDER=http`), if UAT answers need it | `RERANK=auto` turns it on; no code change |
| C9 | Red-team programme, WAF, VAPT, incident/continuity drills, AU's approved wording | Code card/KB stop switches added; no claim of independent security approval. Guardrails and security: red-team set, kill switches, WAF, VAPT, CERT-In runbook, AU's approved wording | PROJECT-GUIDE §26 |
| C10 | Multi-AZ RDS, two nodes in two zones, private endpoints; load test; cost sheet for production volumes | AU's volumes first |
| C11 | AU privacy and governance approval, then enforce approved retention/deletion across all stores/backups | Regex is not universal anonymisation; encrypted audio and linked audit remain personal data. FREE-AI mapping in `docs/rbi-compliance-check.md`. |
| C12 | Real adapter durable idempotency/reconciliation, including crashes and interruption near writes | Consuming one confirmation prevents duplicate dispatch, but cannot atomically commit an external bank write with our database. |

## Not planned (on purpose)

- Microservices, LangChain, Kafka, a separate vector database (ADR 0001, 0002).
- An LLM reranking call, or a small CPU reranker: measured, slower and no better (ADR 0013).
- Server-side WebRTC: phone calls don't use it (ADR 0009).
