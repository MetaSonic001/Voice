# The bank, organised for calls (draft)

**Status:** used by the agent since ADR 0006. Drafted from what is already in the repo (the KB documents, the mock bank, `catalog.json` departments).
Not yet checked against AU's full product list. Items marked **(confirm)** need AU's material or AU's people.

A website menu is organised for browsing and selling. This map is organised around **what callers ask** and **what the
agent may do**. It has three levels: department → product → asks. Each ask has a kind:

| Kind | Meaning | Needs |
|---|---|---|
| **P** public | About the bank's products and rules | Nothing; KB or rate table |
| **O** own data | About the caller's own accounts, cards, loans | Verified caller |
| **A** action | Changes something | Verified caller + explicit "yes" + policy |
| **H** people only | Must go to a person (AGENTS.md list, or not supported) | Handover with context |
| **X** not supported | Out of scope | Say so plainly, offer the nearest help |

## 1. Sources

| Source | What it covers | In repo? |
|---|---|---|
| `CASA+TD KB.docx` | Savings, current, salary accounts; FD, RD | Yes (KB) |
| `CC KB.docx` | Credit cards | Yes (KB) |
| `Assets_KB.docx` | Loans (home, vehicle, gold, personal, business…) | Yes (KB) |
| `MF HI LI 3IN1 KB.docx` | Mutual funds, health and life insurance, 3-in-1 account | Yes (KB) |
| `rates-at-a-glance_23rdApr'2026.pdf` | Deposit rates | Yes (KB) |
| Mock bank (`mock_corebank.py`, `mockbank/systems.py`) | What own data exists: accounts, FDs, loans, cards, transactions, charges | Yes |
| AU public website, MITC, schedule of charges, grievance policy | Full product list, charges, escalation | **(confirm)**, to collect |
| AU call-centre process and internal APIs | What can really be done on a call | **(confirm)**, from AU |

## 2. The tree

Departments match `catalog.json` → `settings.departments` (fraud, credit_cards, debit_cards, payments, loans,
deposits, digital, sales, priority, general), so handover routing does not change.

```
AU SMALL FINANCE BANK
├── FRAUD AND SECURITY  (priority 1, always open)
│   ├── Unknown / unauthorised transaction ......... A (block card)  H (dispute, fraud team)
│   ├── Lost or stolen card ........................ A (block)  H
│   ├── Shared OTP / PIN / phishing ................ A (block)  H
│   └── "Is this call/SMS from AU?" ................ P
├── DEPOSITS
│   ├── Savings account (incl. salary, 3-in-1) ..... P features, minimum balance, charges   O balance, transactions, charges applied
│   ├── Current account ............................ P   O
│   ├── Fixed deposit .............................. P rates, tenure, premature rules, tax   O my FDs, maturity, interest   H close / premature close
│   ├── Recurring deposit .......................... P rates   O my RDs   H close
│   └── Account servicing .......................... P how to (KYC, nominee, statement, cheque book)   H address / mobile change
├── CARDS
│   ├── Debit card ................................. P types, fees, limits   O my cards, status   A block, unblock (confirm), controls (online/intl/contactless)   H replacement (confirm)
│   └── Credit card ................................ P fees, rewards, features   O due, limit, status   A block, controls   H limit change, payment, refund
├── LOANS
│   ├── Home / vehicle / gold / personal / business  P rates, eligibility, documents   O my loans, EMI, next due, outstanding   H foreclosure, rate change, statements (confirm)
│   └── Loan against FD ............................ P   (confirm whether AU offers it on calls)
├── PAYMENTS
│   ├── UPI / IMPS / NEFT / RTGS ................... P limits, timings, charges   O was my transfer done? (confirm: mock bank has transactions only)   H failed / pending payment
│   └── ATM cash not dispensed, double charge ...... H (payments team)
├── DIGITAL
│   └── AU 0101 app, net banking, UPI registration . P how to   H locked out, technical issue
├── INVESTMENTS AND INSURANCE
│   └── Mutual funds, health, life insurance ....... P (KB)   H advice or purchase (sales)
├── SALES
│   └── Open an account, new loan, new card, FD .... P   A take a lead (name, need, callback time)
├── PRIORITY BANKING (Royale)
│   └── Relationship manager ....................... H
└── GENERAL
    ├── Complaint .................................. A raise a ticket   H escalate
    ├── Talk to a person ........................... H (always allowed)
    └── Small talk, thanks, goodbye ................ code
```

**Added on 23 Dec 2026, after comparing this tree with the 3,742 pages of the bank's website.** No new department was needed;
each subject joined the one it fits. All are **P** (public answers); anything more goes to a person.

| Department | Added |
|---|---|
| Deposits | NRI accounts (NRE, NRO, FCNR), escrow, nominee, cheques and positive pay, TDS |
| Cards | Prepaid card, loan and EMI on a card |
| Payments | Bill payment, FASTag, money abroad, forex card, merchant QR / soundbox / POS |
| Digital | WhatsApp banking, video banking |
| Loans | Tractor, farm, against property, overdraft, bank guarantee and trade finance, government schemes |
| Investments | IPO, demat, NPS, Atal Pension, motor insurance |
| Fraud | Threat of arrest on a video call ("digital arrest") |
| General | Lockers, doorstep banking, KYC, a customer who died, ombudsman, former Fincare customers |

No page was found for: commercial cards, PM SVANidhi, sovereign gold bonds. PMS has one page. The agent says it doesn't have
that and offers a person.

## 3. From the tree to the conversation set

For each product with a P, O or A ask, the conversation set (Phase 1) has at least:

- one plain question per kind, in English, Hindi and Hinglish;
- one switch away and back;
- one correction ("no, the other card");
- one two-in-one ("block my card and what's my balance");
- for A: one "no" and one change of mind at the confirm step;
- for O: one attempt before verification (must not disclose).

That gives roughly 40 product rows × 3–4 conversations ≈ 150, matching the plan.

## 4. Open questions for AU

**Owner's answer (20 Dec):** none of these exist yet for the POC; we assume, and mark the assumptions. AU gives the
official answers after the POC is validated. AU's files are identical to the repo's (`baseline.md` §4).


1. Which servicing requests can the agent do on a call, and which only by a person or in a branch?
2. Is there an official list of call reasons (IVR menu or CRM categories)? It would replace our guesses in §2.
3. Which sentences are legally fixed (disclosures, consent, recording notice, OTP wording)?
5. Which team takes NRI, forex, merchant and business-loan calls? Today they go to the nearest existing team.
4. Fraud: what exactly must happen on a fraud call (block first? reference number? timelines from RBI rules)?
