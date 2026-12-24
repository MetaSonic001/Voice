# ADR-0008: Customer data: India-only stateless LLM calls, masking, token at the bank, tamper-evident audit

- **Status:** Accepted. Selective bank reads and database row-level security are designed, not built (see below)
- **Date:** 2026-11-04, updated 2026-12-22
- **Deciders:** project owner
- **Was:** 0014, 0015, 0025, 0026, 0027, and the data part of 0042

## Context

Calls carry card numbers, Aadhaar, PAN and account data. Text goes to an LLM, logs and reviews. The bank must be able to show
what was said and that nobody changed the record.

## Decision

1. **LLM calls are stateless and stay in India:** `store=false`, an India profile (`in.…`, Mumbai and Hyderabad), never `apac.`
   or global. No Bedrock agents, sessions or memory. The conversation lives only in our Postgres. Bedrock's own logging keeps no
   message text.
2. **Masking before anything leaves:** rules with checksums (card, Aadhaar, PAN, phone, email, UPI, account number) for the LLM,
   history, logs and traces. The bank-side PII model (`PII_GUARD`) adds names. It is a second line of defence, not a guarantee.
3. **What the model sees:** the last turns, call facts and names of data slots, never the customer's figures. Answers built from
   customer data are left out of its history, the summaries and the judge.
4. **One customer can't see another's data:** the bank's API checks a signed customer token made after the keypad code. The
   customer id never comes from the LLM.
5. **Audit:** each turn holds a hash of the turn before it, so an edit shows. Recordings are encrypted (AES-GCM).
6. **With AU's real APIs:** a table in code says which reads each request needs, and only those run. One failed read doesn't
   break another answer.
7. **With staff sign-in (SSO):** row-level security on our call tables, by role and department.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Stateless calls + our database** | We choose what the model sees; one record to keep or erase | We build the prompt each turn |
| Conversation kept at the provider | Less to send | History billed again every turn; a 30-day copy outside our control |
| An LLM or remote service masks text | Flexible | Sends the data out to find it; slower |
| Row-level security now | Earlier defence | No staff logins, so nothing to filter on |
| Read all bank data every time (today, mock only) | Simple | Too much data and too many calls for real systems |

## Consequences

- **Harder:** until staff sign-in exists, anyone who can open the staff pages can read calls: dummy data only. Caller audio goes to
  the speech vendor unmasked. Production needs managed keys, write-once storage and a retention policy.
- **Revisit when:** SSO arrives, AU's API gateway is known, or AU's legal team gives its DPDP and RBI reading.
