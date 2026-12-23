"""General: greetings, what the agent can do, and bank-wide questions that belong to no product line (branches and
timings, NRI services, other products) from the knowledge base; complaints and the status of a request; a person.

Playbook: brain/content/departments/general/playbook.md
"""

from app.agent.departments import Department, register
from app.departments.general import requests  # noqa: F401  (registers `report_problem` and `request_status`)

DEPARTMENT = register(Department(
    name="general",
    about="greetings, what you can help with, and bank-wide questions of no single product line: branches and "
          "timings, NRI services, other products; a complaint about our service, the status of a complaint; asking "
          "for a person",
    # no own data here: a security check asked under general is re-filed to deposits
    capabilities=("kb_search", "report_problem", "request_status", "connect_person"),
    team="general",
))
