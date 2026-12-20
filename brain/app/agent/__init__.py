"""Vaani: the one-call agent (ADR 0040, research/plan.md). Entry point: `agent/turn.py` `Agent.turn`.

protocol.py  the one call's output format (header lines + words), read while it streams
prompt.py    the call's messages, static part first (cached)
policy.py    what code allows (departments, capabilities, verification)
slots.py     customer facts as slots: values stay in code
checks.py    every sentence checked before it is spoken
memory.py    what the agent remembers across turns (code-owned)
search.py    the early search and its gate
turn.py      one turn
"""
