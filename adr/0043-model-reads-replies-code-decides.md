# ADR-0043: The model reads unclear replies; only code can change a card

- **Status:** Accepted
- **Date:** 2026-12-23
- **Deciders:** project owner

## Context

- When code had asked a card question ("which card?", "temporarily or permanently?", "shall I go ahead?"), word rules
  read the reply. Four live calls on 22 Dec 2026 showed where that breaks:
  - "Nahi, mujhe block nahi karna hai" was not taken as a no. Both engines ran (about 5 s) and offered a transfer.
  - "Tell me about home loans" was answered with "temporarily or permanently?".
  - The same question was asked three times. A question the caller spoke over was lost.
- Adding a rule per phrase does not end. The model understands these replies, and it already runs once per turn.
- The danger: a model can misread. A misread "yes" must never block a card.

## Decision

The model says what a reply means. Code decides what happens. **No model output can carry out a card change.**

| Reply | Who reads it | What can happen |
|---|---|---|
| A clear yes to exactly this change (`consents_to`, ADR 0042) | Code, no LLM call | The change is made |
| A plain "no" | Code, no LLM call | Cancelled |
| The card or block type clearly named | Code, no LLM call | Code asks the confirmation question |
| Anything else | The model, in its one call: `@reply no / choose / yes / other / unfinished` | See below |

- `no`: cancelled. Another request in the same sentence is answered after a short "Okay, I won't do that."
- `choose`: code checks the choice against the caller's own cards, then asks the confirmation question.
- `yes`: **not a yes.** Code asks the exact question once more. If the next reply is unclear too, it offers a person.
- `other`: the new topic is answered and the card question is asked again, at most twice. A lost card is mentioned once
  more as the call ends.
- `unfinished`: "Yes, go on."
- The model sees the open question without card digits.
- If the model is down, the word rules read the reply as before.

**One list of open requests.** `@also` puts another request from the same sentence on the agenda the older engine
already keeps (`services/agenda.py`). Code offers it when the first is done: "Shall I go on to your balance?".
A question the caller spoke over is shown to the model on the next turn.

**Memory of account answers.** The next turn sees what was said with slots left in ("Your account ending
{acct.1.last4} has {acct.1.balance}"), never the values. This also closes a gap: an account answer that ended in a
question had its values sent to the model with the next turn.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Model reads, code decides and needs its own clear yes** | Understands free speech; a misreading costs one extra question | A longer prompt; an unusual "yes" is asked again |
| Model's yes is enough | Fewest questions | One misreading blocks a customer's card |
| Model and code must both see a yes | Safe | An extra LLM call on every plain "yes", and no safer than code's own check |
| More word rules | No model risk | Never complete; the cause of these bugs |
| A second LLM call to classify replies | Separate prompt | About one second more on these turns |

## Consequences

- **Easier:** refusals, choices, changes of subject and unfinished sentences in any words, in one call.
- **Harder / costs:** the fixed prompt is about 4,000 characters longer (cached by Bedrock after the first call). The
  model can wrongly read a "no" and cancel; the caller hears it said and can ask again.
- **Not measured yet:** the real model on the new prompt. Pack `replies` on Bedrock, then the smoke pack.
- **Revisit when:** the `replies` pack or live calls show more than a few wrong readings, or the bank asks for a
  second factor before a permanent block.

## Links

ADR 0040, 0041, 0042. `brain/app/agent/turn.py` (`_reply_read`, `_answer_open`), `brain/app/services/journeys.py`
(`clear_answer`, `as_read`), `tests/integration/brain/test_vaani_replies.py`. Similar practice:
[Kore.ai: the model proposes, the runtime commits](https://www.kore.ai/blog/transaction-safety-for-voice-agents-the-model-proposes-the-runtime-commits),
[LiveKit: decisions](https://docs.livekit.io/agents/logic/decisions/).
