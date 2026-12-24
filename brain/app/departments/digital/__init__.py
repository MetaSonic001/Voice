"""Digital (research/domain-map.md, DIGITAL): the AU 0101 app, net banking, UPI registration: how-to questions from
the knowledge base. A caller locked out or with a technical fault goes to a person.

Playbook: brain/content/departments/digital/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="digital",
    about="the AU 0101 mobile app, net banking, WhatsApp and video banking, UPI registration: how to do things, features, limits",
    capabilities=("kb_search", "connect_person"),
    team="digital",
))
