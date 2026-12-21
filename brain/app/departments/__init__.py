"""Vaani's departments (ADR 0041), following the bank's tree in research/domain-map.md. Importing this package registers each one with the engine
(app/agent/departments.py) and their capabilities (app/agent/capabilities.py). The order is the order the model reads
them in its department index.

Each department: `app/departments/<name>/__init__.py` (manifest and its own capabilities) +
`brain/content/departments/<name>/playbook.md` (its rules, a locked prompt) + `tests/unit/brain/departments/`.
`common.py`: capabilities every department may use (kb_search, verify).
"""

from app.departments import common  # noqa: F401  (kb_search, verify)
from app.departments import deposits, cards, loans, digital, investments, general  # noqa: F401,E402  (each registers itself)

# Still v1's (agent/departments.V1_DEPARTMENTS): fraud, payments, sales, priority banking, complaints, talk to a person.
