# ADR-0013: UAT on AWS EKS: one CPU node, no GPU

- **Status:** Accepted
- **Date:** 2026-11-25
- **Deciders:** project owner, with AU's infrastructure team
- **Was:** 0031, and the earlier ECS plan (0028, 0030)

## Context

AU's infrastructure team runs EKS and asked for a small UAT: one server, no GPU, no SageMaker.

## Decision

1. **EKS in Mumbai** with one `m7i.xlarge` (4 vCPU, 16 GB): one brain pod, one UI pod, one internal load balancer.
2. **Around it:** RDS PostgreSQL with pgvector, S3, Secrets Manager, CloudWatch, one IAM role for the brain, and Bedrock with
   GPT-5.6 Luna (India profile).
3. **All API routes are under `/api`.** The load balancer sends `/api/*` to the brain (port 8000), the rest to the UI (8080).
   Health checks stay at the root.
4. **No reranker** without a GPU ([0003](0003-hybrid-search-reranker-only-on-gpu.md)). The image holds only the embedding model.

About ₹37,800 a month with GST (the cost sheet, tab UAT). Files: `deploy/eks/`, steps: `deploy/README.md`.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **EKS, one CPU node** | AU's platform; cheapest | One brain copy |
| ECS on EC2 (planned 19–23 Nov) | Large images cached on the server; quick restarts | Not AU's platform |
| Fargate | No servers | Pulls a several-GB image at each start; no choice of CPU |
| A GPU server or SageMaker for search | Better first passage | Cost; not wanted for UAT |

## Consequences

- **Harder:** a deploy is a 1–2 minute break, a node failure 5–10 minutes. Fine for UAT only.
- **Revisit when:** shared state allows a second brain copy ([0002](0002-one-postgres-no-redis-or-vector-database.md)), or a GPU is available.
