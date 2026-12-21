"""Investments and insurance (research/domain-map.md, INVESTMENTS AND INSURANCE): mutual funds, health and life
insurance, the 3-in-1 account: product questions from the knowledge base only. Advice or buying goes to v1's sales
team: the agent never recommends an investment.

Playbook: brain/content/departments/investments/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="investments",
    about="mutual funds, health and life insurance, the 3-in-1 account: what the bank offers and its features",
    capabilities=("kb_search",),
    team="sales",
))
