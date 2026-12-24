"""Fraud and security: a lost or stolen card, a payment the caller doesn't recognise, a shared OTP or PIN, a scam.

The steps are the bank's (services/journeys.fraud), each said by code: protect first (the card is blocked after a clear
yes), find the payment from what the caller said and never guess it, then a dispute and the fraud team.

`screen` is the safety net: the few sentences that must start those steps whatever the model filed them as.

Playbook: brain/content/departments/fraud/playbook.md
"""

from app.agent.departments import Department, register
from app.departments.fraud.report import screen  # (also registers `report_fraud`)

DEPARTMENT = register(Department(
    name="fraud",
    about="a lost or stolen card, a payment they don't recognise, a shared OTP or PIN, a scam, a "
          "suspicious call or a threat of arrest; how to stay safe",
    capabilities=("report_fraud", "kb_search", "connect_person"),
    team="fraud",
    screen=screen,
))
