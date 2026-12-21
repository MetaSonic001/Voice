"""Cards: debit and credit cards. Product questions (variants, fees, lounge access, rewards) from the knowledge base;
the verified caller's own cards and credit card bills (read only); and the card changes this line may make itself:
block, unblock and channel controls, each after an explicit "yes" (card_action, run by v1's tested card journey).

A lost or stolen card, an unknown payment or a shared OTP is fraud first: those words never reach the model (policy,
fraud first) and v1's fraud journey takes the turn. Limits, PIN, replacement and bill payments go to the card teams.

Playbook: brain/content/departments/cards/playbook.md
"""

from app.agent.departments import Department, register
from app.departments.cards import actions  # noqa: F401  (registers `card_action`)

DEPARTMENT = register(Department(
    name="cards",
    about="debit and credit cards: variants, fees, lounge access, rewards; the caller's own cards and credit card bills "
          "(read only); blocking, unblocking and switching card channels on or off (with the caller's yes)",
    capabilities=("kb_search", "verify", "card_action"),
    team="debit_cards",
    guarded=("action", "action_target", "block_type"),  # left for a side question: parked, then asked again
))
