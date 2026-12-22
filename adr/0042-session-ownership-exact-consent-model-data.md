# ADR-0042: Session ownership, exact consent and what the model may see

- **Status:** Accepted
- **Date:** 2026-11-25 (written at the office as "0032"; added here with a free number on 2026-12-22)
- **Deciders:** project owner

## Context

- Knowing a session's id was enough to use that session. An id is not proof of who is calling.
- The reader of "yes" accepted any short sentence with a "yes" word in it. "Ok, let me think" could change a card.
- Repeated answers, mixed turns and the after-call judge need the same rule on customer data as the main answer path.
- A failed reply from the bank does not prove that a change did not happen.
- For UAT (synthetic data), the private load balancer and AU's network rules decide who can reach the service. They do
  not say which member of staff it is.

## Decision

**Session ownership**
- Each session gets a random token once. Only its SHA-256 hash is stored, and it is cleared at logout or hang-up.
- Every request with a session id needs the token (`X-Session-Token`, or the start frame of a live call).
- Browser WebSockets from another origin are refused.

**Exact consent for card changes** (`services/confirm.py`, `consents_to`)
- Only a closed list of words counts. Any other word (a condition, a doubt, another topic) is not a yes.
- The yes must fit the change that was asked about: the same operation, direction and card.
- An unclear reply gets the same question once more. A second one is handled as a normal turn. The card stays as it is.
- "Connect me to an agent" instead of a yes: the caller is transferred and the card stays as it is.
- The caller's verification is checked again just before the change.
- If the bank does not confirm the change, the agent never says that it worked or that it failed.
- The same rule covers authored journeys (`services/flows.py`).

**What the model may see**
- Answers built from customer data are left out of the model's history, the summaries and the judge. The audit keeps them.
- Masking caller text is an extra layer. It does not make speech anonymous.

**One at a time:** one caller's keypad-code steps run one after another, with a lock inside the brain process.

## Options considered

| Option | Decision |
|---|---|
| Checks in code, a session token, less data to the model | **Chosen:** no extra model call, no new library |
| Stronger prompts only | Cannot prove who owns a session or enforce consent |
| A remote PII service on every turn | Not added: slower, needs vendor approval and language checks |
| Staff SSO and shared OTP state now | Later: production scope; UAT runs one brain |

## Consequences

- An unusual but real yes is sometimes asked again. That is on purpose.
- Reloading the page starts a new session, because the token lives only in the browser's memory.
- Whoever holds the token has the session, so TLS and a trusted UI host matter.
- The judge does not score correctness when customer data was withheld. People still need to review those calls.

**Not done yet**
- The office version asked for the waiting confirmation to be used up in one database step *before* the change. Today it
  is cleared after the reply. Needed before more than one brain copy runs.
- A real bank adapter needs a lasting idempotency key and a check of uncertain changes.
- Staff login (SSO) and roles, before a pilot or real customer data.

## Implementation notes

- Session tokens: migration `016_session_access.sql` (the office's `014_session_access.sql` is an earlier copy).
- **22 Dec 2026:** the strict check had been written but was never called. "Ok let me think" and "sure after my payment
  clears" both blocked a card in an offline check. Now wired in for v1, Vaani and authored journeys, with tests in
  `tests/unit/brain/test_journey_replies.py`.

## Links

[Caller verification (0010)](0010-verification-keypad-otp.md), [the LLM understands, code decides (0008)](0008-llm-understands-code-decides.md),
[Vaani departments (0041)](0041-vaani-departments-as-packages.md), [pending work](../context/pending-work.md)
