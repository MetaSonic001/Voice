"""Identity: start the caller's verification (registered mobile + keypad code, services/auth.py).

The agent runs the keypad step itself (it needs the session, not a Result), so `run` is never called; the entry is
here so the model sees it in the one list and policy treats it like every other capability.
"""

from app.capabilities.registry import Capability, Context, Result, register


async def _not_run(ctx: Context, args: dict) -> Result:  # pragma: no cover - the agent handles verify itself
    raise RuntimeError("verify is run by the agent")


register(Capability(
    name="verify", department="accounts", access="public",
    what="Start the security check (a code on the keypad) before any of the caller's own data. Use it when they ask "
         "about their own accounts, deposits, loans, cards or transactions and are not verified yet.",
    args="{}", run=_not_run))
