"""Vaani: the one-call agent (ADR 0040, 0041). Entry point: `agent/turn.py` `Agent.turn`.

This package is the engine: it knows no department and no bank operation.
protocol.py      the one call's output format (header lines + words), read while it streams
prompt.py        the call's messages, static part first (cached)
policy.py        what code allows (departments in scope, capabilities, verification, kill switches)
departments.py   the department registry (the departments themselves: app/departments/)
capabilities.py  the capability registry and its types (the capabilities: in the department packages)
slots.py         customer facts as slots: values stay in code
checks.py        every sentence checked before it is spoken
memory.py        what the agent remembers across turns (code-owned)
search.py        the early search and its gate
turn.py          one turn
"""
