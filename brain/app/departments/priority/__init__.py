"""Priority banking (Royale customers and their relationship managers): benefits from the knowledge base, and a transfer to
the relationship manager's team.

Playbook: brain/content/departments/priority/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="priority",
    about="Royale and priority banking: benefits, and their relationship manager",
    capabilities=("kb_search", "verify", "connect_person"),
    team="priority",
))
