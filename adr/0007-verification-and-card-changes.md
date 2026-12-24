# ADR-0007: Keypad code for verification; only code's own clear "yes" can change a card

- **Status:** Accepted
- **Date:** 2026-11-04, updated 2026-12-23
- **Deciders:** project owner
- **Was:** 0010, 0016, 0042 (session and consent), 0043

## Context

Personal data and card changes need a verified caller. A spoken code would pass through speech-to-text, the LLM and the logs.
Word rules once took "Ok, let me think" as a yes, and missed "Nahi, mujhe block nahi karna hai" as a no.

## Decision

1. **Registered mobile + 6-digit code on the keypad.** It expires, with 3 tries and 3 resends. The code never reaches
   speech-to-text, the LLM, the history or the logs.
2. **What each request needs:**

   | Level | Examples |
   |---|---|
   | Open | Product information |
   | Verified | Balance, transactions |
   | Verified + explicit yes | Block or unblock a card, switch a card channel on or off |
   | People only | Closing an FD, payments, limits, address or mobile changes, refunds |

3. **Who reads the reply to "Shall I go ahead?":**

   | Reply | Read by | Result |
   |---|---|---|
   | A clear yes to exactly this change (a closed list of words) | Code | The change is made |
   | A plain no | Code | Cancelled |
   | Anything else | The model | Cancel, choose, change subject or go on. **Its "yes" only makes code ask again** |

   No model output can change a card. Where nothing on an account changes (a complaint, a transfer), the model's yes is enough.
4. **After the yes:** verification is checked again, the change runs with an idempotency key, the result is read back. If the bank
   doesn't confirm, the agent never says it worked or failed.
5. **Each call session has its own random token;** only its hash is stored. Knowing a session id is not enough.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **Model reads, code needs its own clear yes** | Free speech works; a misreading costs one extra question | An unusual yes is asked again |
| The model's yes is enough | Fewest questions | One misreading blocks a customer's card |
| Only word rules | No model risk | Never complete |
| Spoken code, security questions | No keypad | Secrets in transcripts; weak |
| Voice biometrics | Smooth | Consent, spoofing and compliance work |

## Consequences

- **Harder:** production needs keypad tones from the phone line and AU's real OTP service. Before a second brain copy runs, the
  waiting confirmation must be used up in one database step.
- **Revisit when:** AU defines its verification rules and what may be done by voice.
