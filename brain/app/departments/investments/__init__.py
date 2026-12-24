"""Investments and insurance (research/domain-map.md, INVESTMENTS AND INSURANCE): mutual funds, health and life
insurance, the 3-in-1 account: product questions from the knowledge base only. Advice or buying goes to the sales
team: the agent never recommends an investment.

Playbook: brain/content/departments/investments/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="investments",
    about="mutual funds, IPO, demat and the 3-in-1 account, pension (NPS, APY), life, health and motor insurance: what the "
          "bank offers and its features",
    capabilities=("kb_search", "connect_person"),
    team="sales",
))
