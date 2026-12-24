"""Cards: debit and credit cards. Product questions (variants, fees, lounge access, rewards) from the knowledge base;
the verified caller's own cards and credit card bills (read only); and the card changes this line may make itself:
block, unblock and channel controls, each after an explicit "yes" (card_action, run by services/journeys.action).

A lost or stolen card, an unknown payment or a shared OTP is the fraud department's, also when the model files it here
(`card_action` moves it, actions.to_fraud). Limits, PIN, replacement and bill payments go to the card teams.

Playbook: brain/content/departments/cards/playbook.md
"""

from app.agent.departments import Department, register
from app.departments.cards import actions  # noqa: F401  (registers `card_action`)

DEPARTMENT = register(Department(
    name="cards",
    about="debit, credit and prepaid cards: variants, fees, lounge access, rewards, loan or EMI on a card; the caller's own cards and credit card bills "
          "(read only); blocking, unblocking and switching card channels on or off (with the caller's yes)",
    capabilities=("kb_search", "verify", "card_action", "connect_person"),
    team="debit_cards",
))
