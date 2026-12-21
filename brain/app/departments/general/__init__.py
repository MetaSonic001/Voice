"""General: greetings, what the agent can do, and bank-wide questions that belong to no product line (branches and
timings, NRI services, other products) from the knowledge base.

Playbook: brain/content/departments/general/playbook.md
"""

from app.agent.departments import Department, register

DEPARTMENT = register(Department(
    name="general",
    about="greetings, what you can help with, and bank-wide questions of no single product line: branches and "
          "timings, NRI services, other products",
    capabilities=("kb_search",),  # no own data here: a security check asked under general is re-filed to deposits

    team="general",
))
