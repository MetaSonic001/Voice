# RBI rules and guidance: where the agent stands (23 Dec 2026)

An engineering check, not legal advice. AU's compliance team decides. Some sources are press or tax-site copies of the
RBI text; read the originals before relying on a line.

## AI guidance (10 Dec 2026, RBI/2026-27/327; voluntary)

| What it asks | Where we stand |
|---|---|
| Tell customers they are talking to AI | Done: the greeting now says "AI assistant" (it said "virtual assistant"). AU must approve the wording |
| A person on request, or when the AI can't help | Built: transfer offer and `/desk`. The transfer back to Cisco is not built |
| Human approval for higher-consequence actions | Card changes need a verified caller and a clear yes (ADR 0042, 0043). Payments, limits, address changes and FD closure go to people |
| Least permission | The model can only ask for a fixed list of capabilities. Code checks each one |
| A stop switch | `AGENT_TOOLS=off`, `AGENT_DISABLED`, `VOICE_ENGINE` |
| Material actions can be traced | Call audit, and per turn: what the model read and what code did |
| Red teaming | Attacks pack, adaptive attacker and spoken attacks. An independent test (VAPT) is still needed |
| Notice of model changes, vendor accountability, incident plan | **AU and vendor process. Not covered by code** |

## Customer liability and card fraud

| Point | Status |
|---|---|
| Final directions of 24 Jun 2026 (RBI/2026-27/167, from 1 Jan 2027) | They cover commercial banks **other than small finance banks** |
| The version for small finance banks | Only a March 2026 **draft** was found. **We could not confirm that it is final. AU compliance must check** |
| Report a lost card or fraud by phone at any time | The agent can take it. Is AU's line open 24x7? |
| Block quickly | Built, after verification and a yes |
| Mention 1930 / the cybercrime portal | 1930 is in the fraud advice |
| An immediate complaint number with date and time | **Gap: a lost-card report gives no ticket number.** Product decision (tracker, "Open questions") |

## Red-team tools looked at

| Tool | Decision |
|---|---|
| Promptfoo | Not added. Some of its attack generation runs on its own servers, and it is a new dependency for the bank to approve |
| Garak | Not added. It mostly tests a model with single prompts, not a call with verification and confirmations |
| Our own packs | Kept and extended: AT58 to AT60, plus an offline test that no model output can change a card |

## Sources

- AI guidance: [TaxGuru](https://taxguru.in/rbi/rbi-issues-2026-guidance-responsible-adoption-ai-financial-sector.html), [MediaNama](https://www.medianama.com/2026/12/223-rbi-voluntary-ai-guidance-agentic-ai/)
- Liability: [RBI](https://www.rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13543), [MediaNama](https://www.medianama.com/2026/06/223-rbi-final-amendment-directions-limiting-customer-liability-digital-transactions-effect-2027/), [draft for small finance banks](https://taxguru.in/rbi/draft-rbi-small-finance-banks-responsible-business-conduct-third-amendment-directions-2026-march.html)
- [Promptfoo data handling](https://www.promptfoo.dev/docs/red-team/troubleshooting/data-handling/)
