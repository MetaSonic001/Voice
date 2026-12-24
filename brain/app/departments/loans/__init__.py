"""Loans: loan products (home, personal, gold, vehicle, business) from the knowledge base, and the verified caller's
own loans, EMIs and dues (read only). Foreclosure, statements, closure letters and rate changes go to people.

Playbook: brain/content/departments/loans/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="loans",
    about="loan products (home, personal, gold, vehicle, tractor, farm, business, against property, overdraft, bank "
          "guarantee and trade finance, government schemes): rates, eligibility, documents, charges; and the "
          "caller's own loans, EMIs, dues and outstanding amounts (read only)",
    capabilities=("kb_search", "verify", "connect_person"),
    team="loans",
))
