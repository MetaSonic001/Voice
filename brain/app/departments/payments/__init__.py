"""Payments: UPI, IMPS, NEFT, RTGS and ATM cash. How they work and what they cost from the knowledge base; whether the
caller's own payment went through (transactions); and a failed payment, a missing transfer, cash not dispensed or a double
charge, looked up and raised with the payments team after a yes (report_problem).

Playbook: brain/content/departments/payments/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="payments",
    about="UPI, IMPS, NEFT, RTGS and ATM cash, bill payment, FASTag, money sent to or from abroad, forex card, a "
          "shop's QR, soundbox and card machine: limits, timings, charges; whether a payment went through; a failed or "
          "pending payment, cash not dispensed, charged twice",
    capabilities=("kb_search", "transactions", "report_problem", "connect_person"),
    team="payments",
))
