"""What the Vaani agent can do (registry.py). Importing this package registers every capability below."""

from app.capabilities import accounts, identity, products  # noqa: F401  (each registers its capabilities)
from app.capabilities.registry import REGISTRY, Capability, Context, Result, for_prompt  # noqa: F401
