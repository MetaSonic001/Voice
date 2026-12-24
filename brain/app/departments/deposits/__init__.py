"""Deposits: savings and current accounts, fixed and recurring deposits. Product questions from the knowledge base;
the verified caller's own accounts, deposits and transactions (read only). Closing a deposit, KYC or address changes
go to people; a charge they question can be sent for review (report_problem).

Playbook: brain/content/departments/deposits/playbook.md
"""

from app.agent.departments import Department, register
from app.departments.deposits import transactions  # noqa: F401  (registers `transactions`)
from app.departments.deposits.tenure import covering_part, table_note

DEPARTMENT = register(Department(
    name="deposits",
    about="savings, current and NRI accounts (NRE, NRO, FCNR, escrow), fixed and recurring deposits: rates, charges, "
          "minimum balance, rules, nominee, cheques, tax deducted on interest; "
          "and the caller's own accounts, deposits, balances and transactions (read only)",
    capabilities=("kb_search", "verify", "transactions", "report_problem", "connect_person"),
    team="deposits",
    passage_note=table_note,
    more_passages=covering_part,
))
