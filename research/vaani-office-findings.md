# Vaani: what the office runs found, and what was changed (21-22 Dec 2026)

> **23 Dec 2026: the older engine ("v1") has been removed (ADR 0006).** Where this document describes v1, two engines or
> `AGENT_ENGINE`, read it as history. Today's design: `reference/PROJECT-GUIDE.md` §5 and §33.6b.

Every problem the office tests (Bedrock, GPT-5.6 Luna, the real knowledge base) found between 21 and 22 Dec, how each
was traced to its cause, what was changed, and the evidence before and after. Section 4 explains the search
(retrieval) change in depth. Branch `vaani`, commits `2e4017a` to `821019a`.

## 1. Where we stand

| | 21 Dec, first A2 on departments | 22 Dec, last A2 |
|---|---|---|
| A2 score (one call, 8 turns, KB-backed questions) | not scored; 3 wrong turns out of 8 | **11/11** |
| Product questions answered from the KB | 2-year FD refused | Platinum ₹25K, RD ₹100, FD 7.50%, lounge cards, gold loan ₹750 |
| "Hello" | an LLM call, 1.5 s | code, 37-57 ms |
| Card block with a side question | not reached (the side answer asked its own question) | answered, block asked again, "no" cancels |
| Prompt cache across turns | 0 tokens | 3,351-3,390 tokens from turn 2-3 |
| First words (most turns) | 0.8-2.0 s | 0.75-2.1 s in calm runs; 1.7-5.7 s in the last two runs (section 5) |
| Offline tests | 777 pass | 797 pass at `148f930`; the last change ran unit + Vaani tests only (281 pass) |

Not yet proven: speed (section 5), Hindi and Hinglish through Vaani on Bedrock (A1 has one Hinglish turn), live voice
calls through Vaani, and the conversation set (B2).

## 2. The office runs, in order

| Run | Date | Result | What it showed |
|---|---|---|---|
| A1 departments | 21 Dec | 7/7 | Luna writes the department format and picks the right department |
| A2 departments | 21 Dec | 5 problems | cache 0 on every first call; "Hello" took an LLM call; balance after a colleague offer got the offer again; 2-year senior FD refused; side question ended in a question |
| A2 v2 | 22 Dec | 3 problems | Responses route works and streams, cache from turn 3; FD refused again; lounge refused with the right passages; "Please block my debit card" taken as a yes |
| R1 route test | 22 Dec | 13/14 each | ConverseStream and Responses tie on speed and answers (section 3.1) |
| A2 v3 (first try) | 22 Dec | stopped at T4 | a test-script fault: "₹" arrived as "?" (section 3.9) |
| A2 v3 | 22 Dec | 10/11 | gold-loan fee refused: a search fault (section 4) |
| A2 v3 again | 22 Dec | 10/11 | gold loan fixed; "which account?" asked as "the first or the second one?" |
| A2 v4 | 22 Dec | **11/11** | everything passes; slow first tokens (section 5) |

## 3. Each problem: symptom, cause, fix, evidence

### 3.1 The prompt was never cached across turns (ConverseStream)

- **Symptom.** A2, 21 Dec: the first LLM call of every turn reported 0 cached tokens; only a turn's second call hit
  the cache.
- **How it was traced.** Bedrock's prompt caching page, GPT-5.6 section: in the automatic mode "a request reads the
  cache only if it starts with an entire earlier request". A turn's second call starts with the whole first call, so it
  hits; the next turn shares only the system message, so it never does. Reusing a shared part needs an explicit
  breakpoint, which the GPT-5.6 Luna model card lists as "Responses API only" (not Converse, not Chat Completions).
- **What was wrong before.** Our ADR and docs said the system message "is cached after the first call". Never checked
  on Bedrock. Corrected.
- **Fix.** Streamed replies go through Bedrock's Responses API (`BEDROCK_STREAM_API=responses`) with a cache breakpoint
  after the system message, `store` false. Same region, same `in.` profile, same key or AWS role. If Bedrock refuses
  the request, the brain logs it once and uses ConverseStream from then on.
- **Evidence.** A2 v2 onwards: 3,301-3,390 cached tokens on first calls from turn 2-3.
- **Route test R1** (same 7 turns, both routes, alternating, twice, no hedging):

  | | ConverseStream | Responses |
  |---|---|---|
  | Passed | 13/14 | 13/14 |
  | First token, median / worst | 944 / 3,986 ms | 988 / 2,083 ms |
  | Whole reply, median | 1,034 ms | 1,022 ms |

  A tie on speed and answers; the cache did not make replies faster at ~3,400 tokens. Converse hit the cache in round
  2 only because the exact same request was sent twice, which never happens in a live call. **Decision: Responses
  stays the default** for its lower input cost (cached tokens cost a tenth: about $0.0007 less per LLM call); speed
  is not the reason. The worst-case numbers are one slow call each and prove nothing either way.
- **Not used: the OpenAI SDK** for this route. It would not remove our AWS request signing (needed with an IAM role on
  EKS) or the Bedrock-only cache fields, and its own retries would fight our hedging.

### 3.2 "Hello" took an LLM call

- **Cause.** Vaani handed small talk to v1 only for thanks, bye, fillers and "say that again"; a greeting went to the
  model (1.5 s).
- **Fix.** A plain greeting (only greeting words, at most four: "Hello", "hi there", "namaste ji") stays with v1, which
  answers with its fixed line. "Hi, FD rate?" still goes to the model.
- **Evidence.** A2 v2 onwards: 37-147 ms, no LLM call.

### 3.3 A short new question during an open offer got the offer again

- **Symptom.** After "shall I connect you to a colleague?", "What is my account balance?" got the offer again.
- **Cause.** v1 treats a question of six words or fewer as being about the open question.
- **Fix.** A question that names another topic is a new request, even when short. During a card confirmation, card
  words do not count as another topic.
- **Evidence.** A2 v2: the balance question asked for the keypad code.

### 3.4 "Please block my debit card" was taken as yes to "shall I connect you?"

- **Cause.** v1's yes/no reader counts "please" as yes.
- **Fix.** For offers (colleague, callback, ticket, more, next item), a "yes" sentence that carries a new request is a
  new request. "Yes please", "haan connect karo" and "yes go ahead" are still yes.
- **Evidence.** Integration test; A2 v3 onwards the block request reached the card journey.

### 3.5 The 2-year senior FD rate was refused

- **Symptom.** "FD rate for senior citizens for 2 years?" refused, twice.
- **How it was traced.** The new record of the passages the model saw showed only rate-card passages and no code note
  naming the row. The rate card PDF was split with the brain's own parser on this laptop: the table is stored in four
  near-identical parts of a few rows each. Ranked with the same search model, the part holding the
  "18 Months 1 Day to 24 Months" row came 5th; only 3 rate-card parts reached the model. The model never saw 7.50%.
- **Fix.** When a deposits question names a tenure and no passage given to the model has the row covering it, code
  adds the best-ranked search result that has exactly one such row. At most one, only from results the search already
  ranked, no new search.
- **Evidence.** A2 v3 onwards: 7.50% (domestic, callable, under ₹3 crore). The A1 answer of 7.60% was right for A1's
  made-up passage; A1 now uses the real rate card rows (7.50%).

### 3.6 "Do your credit cards come with lounge access?" was refused with the answer in front of it

- **Cause.** The passages describe single cards (CS, Zenith+); the model read "your credit cards" as a question about
  all of them and refused.
- **Fix.** One prompt rule: a question about a group is answered by its members: name up to two that do and say it
  depends on the card.
- **Evidence.** A2 v3 onwards: names the cards and their visits.

### 3.7 "Which account?" was asked as "the first or the second one?"

- **Cause.** The model wrote the question itself and, in one run of three, did not name the accounts.
- **Fix.** Code asks, as it already does for cards: when the caller has more than one account and did not say which,
  the transactions step says "Which account should I check: your Digital account ending 4512, or your Value account
  ending 4521?". The playbook tells the model to leave the account out and never ask this itself.
- **Evidence.** A2 v4: code's question, then the transactions of the account the caller named.

### 3.8 Going back to a parked request

- **Added.** When the caller says they want to go back to a request they left for a side question, the model writes
  `@do resume` and code asks that request's exact question again (the model never writes it). The call memory shows
  parked requests by kind only, never their words (they name the card).

### 3.9 The tests themselves

| Fault | Fix |
|---|---|
| A2 asked about things the KB does not hold (RD rate, home-loan documents), so a refusal could be "right" | Every product question is one the KB answers, with the answer it must contain; a refusal is always a fault |
| A2 was read by eye | Each turn prints PASS or FAIL and the run ends with a score |
| A1 used a made-up rate passage (7.60%) | The real rate card rows (7.50%) |
| A1 had a question outside the KB (locker charges) | The RD minimum: in the KB but not in the given passage, so the model must search |
| "₹" in the script arrived as "?" (Windows PowerShell pipes files as ASCII) and broke a pattern | Scripts are ASCII only, other characters as `\u` escapes |

### 3.10 What a turn now records (to find causes faster)

- The passages the model read, each with where it came from (early search or a capability), its section, score and
  any code note (`passages_seen`).
- What the second call wrote in its header (`second_header`), so a refusal shows whether the model said `@cannot`.
- The Bedrock route used and the cache tokens read and written, per call.
- A2 prints when a slow call sent a second copy and which copy won.

## 4. The search change, in depth

### 4.1 How search works

Every question goes through the same search (v1 and Vaani share it):

1. **By meaning.** The question becomes a vector (bge-m3); the 30 passages closest in meaning are taken.
2. **By keywords.** Postgres full-text search over the same passages; 30 are taken.
3. **Fusion (RRF).** The two lists are merged: each passage scores 1/(60 + its rank) in each list it appears in. A
   passage high in both comes first.
4. **The cut.** Without the reranker (no GPU: the office and EKS UAT), the top 6 of the fused list are the candidates
   for the model, if the best one is close enough in meaning.
5. **Source rules.** Expired or not-yet-effective documents are dropped; for a rate question the rate card outranks
   overviews; for a deposits tenure question the rate-table part holding the asked row is added (section 3.5).

With a GPU, a reranker reads each candidate together with the question and reorders them; it is the strongest fix for
ranking mistakes, but UAT has no GPU.

### 4.2 The symptom

A2 v3: the side question "what is the processing fee for a gold loan?" was refused. The KB has the answer in the
Assets document, table "Gold Loan Features": "Processing Fee | Details: Up to Rs 750".

### 4.3 How the cause was found

1. **What the model saw.** The new passage record showed six passages: three gold-loan sections (overview, valuation,
   FAQ), two personal-loan sections and a credit-card loan section. Not the features table. So the model was right to
   refuse; the passage was lost before it.
2. **Is the answer really in the KB?** The Assets document was split with the brain's own parser: the features table
   is one passage, and it holds "Processing Fee ... Up to Rs 750".
3. **Rebuilding the office search on this laptop.** The five KB files were loaded into a private scratch database
   with the brain's own upload code, reranker off as at the office, and the real search run on the same question. It
   gave the same six passages as the office, so the fault was reproduced exactly, with no LLM.
4. **Which half of the search lost it.** The probe printed each passage's rank in both lists:

   | Passage | Rank by meaning | Rank by keywords | Fused |
   |---|---|---|---|
   | Gold loan overview ("Gold loan ... quick processing ...") | 2 | 3 | 1 |
   | Gold loan FAQ | 3 | 7 | 2 |
   | Personal loan features | 8 | 5 | 3 |
   | Gold loan valuation | 4 | 18 | 4 |
   | Credit-card Xpress loan | 12 | 11 | 5 |
   | Personal loan eligibility | 7 | 17 | 6 |
   | **Gold Loan Features (the answer)** | **5** | **23** | **7: cut** |

   Search by meaning did its job (5th). Keyword search put the one passage containing all four words
   ("gold", "loan", "processing", "fee") 23rd.
5. **Why.** The keyword query matched any of the question's words and ranked with Postgres `ts_rank_cd`. That score
   grows with how many times the words appear and how close together they are. It has no idea that "loan" appears in
   hundreds of passages and "processing fee" in a few. A passage that says "gold loan" ten times outscores a table that
   says each word once, even though only the table answers the question.

### 4.4 The fix

Rank keyword matches first by **how many different words of the question a passage contains**, then by the old
score. The features table holds all four question words, so it rises to the top of the keyword list; passages
repeating two of them fall below it.

| | Before | After |
|---|---|---|
| Matching | any word of the question | the same |
| Order | `ts_rank_cd` (repeats and closeness) | distinct question words matched, then `ts_rank_cd` |

It is one database query in `brain/app/services/retrieval.py` (`keyword`). No new library, no re-indexing.

### 4.5 Measured before and after

On the real KB (five files, 213 passages), reranker off, the 79 golden questions that name their source, and the five
A2 questions. No LLM calls.

| | Before | After |
|---|---|---|
| Right passage ranked 1st | 51.9% | **65.8%** |
| Right passage in the top 3 | 77.2% | **84.8%** |
| Right passage in the top 6 (what the model gets) | 92.4% | 92.4% |
| MRR (1 / rank of the right passage, averaged; higher is better) | 0.676 | **0.769** |
| Keyword search alone, right passage in its top 6 | 70.9% | **91.1%** |
| Gold-loan fee | 7th (cut) | **1st** |
| Keyword query time (median over 105 questions) | 7.3 ms | 9.5 ms |

The top-6 figure is unchanged, but the right passage moves nearer the top, which matters because the model reads the
top passages first and the early search's 350 ms window often decides whether a turn needs a second LLM call. The
integration test `test_keyword_search_ranks_a_passage_with_every_word_above_one_repeating_a_common_word` fails on the
old query and passes on the new one.

### 4.6 Would a bigger knowledge base fix it?

No, it would make it worse: more passages repeating common words ("loan", "card", "account") push the one specific
passage further down. That is why this was fixed now. What does help at scale:

| | Effect |
|---|---|
| The reranker (needs a GPU) | Reads question and passage together; the strongest fix for ranking mistakes |
| This change | Removes the worst keyword mistakes on CPU |
| Query time | Grows with the KB: ~2 ms more at 213 passages; to be measured on the bank's full KB |

## 5. Speed: what is known and what is not

| Run | First words, most turns | Hedged calls (second copy sent after 1.8 s) |
|---|---|---|
| A2 v2 | 0.75-2.1 s | not printed yet |
| R1 route test | first token median ~0.95 s, both routes | hedging off |
| A2 v3 | 0.84-3.3 s | not printed yet |
| A2 v3 again | 1.2-5.7 s | 7 turns; the first copy won 6 times |
| A2 v4 | 1.7-4.5 s | 8 turns; the first copy won 7 times |

- When both copies of a request are slow, the delay is at Bedrock at that moment, not in our code. No code that
  affects speed changed between the calm and the slow runs (the search change costs ~2 ms).
- **Not yet ruled out:** that the Responses route suffers more than ConverseStream when Bedrock is busy. The route
  test run straight after a slow A2 answers it (28 calls).
- **A cost in our design:** in A2 v4, T2 and T3 waited 350 ms for the early search, it was not ready (the PII check
  took 601 ms on T3: CPU contention on the laptop), so the first call went without passages, the model asked for a
  search, and the turn needed a second LLM call (+1.2 s). On EKS with its own CPU this should be rarer; to be measured.
- The 1.5 s target is not met in the slow runs. Next steps for speed: the route test at a slow moment, then reasoning
  effort "none" (measured on the conversation set for quality first).

## 6. What is next

1. Live voice calls through Vaani at the office (the console's Voice menu), a fixed script: `office-tests.md` (removed, in git) (V1).
2. B2: the conversation set (regression pack) on Vaani and on v1, same questions, Bedrock: answers, refusals, speed.
3. Speed: the route test at a slow moment; then reasoning effort.
4. Fraud and complaints as Vaani departments (still on v1).
5. Then the decision to merge `vaani` into `main` (it is 13 commits ahead and `main` has nothing new, so the merge
   itself is simple; v1 stays inside as the fallback either way).
