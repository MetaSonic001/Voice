"""Every test gets two markers from its folder (ADR 0039): its type (unit, integration, security, resilience) and its
part (brain, pipecat, tools). So `pytest tests -m unit` or `-m "integration and pipecat"` works and nobody has to
remember to mark a test."""

from pathlib import Path

import pytest

TYPES = ("unit", "integration", "security", "resilience")


HERE = Path(__file__).resolve().parent


def pytest_collection_modifyitems(items):
    for item in items:
        try:
            parts = Path(item.path).resolve().relative_to(HERE).parts
        except ValueError:
            continue
        if len(parts) > 1 and parts[0] in TYPES:
            item.add_marker(getattr(pytest.mark, parts[0]))
            if len(parts) > 2:
                item.add_marker(getattr(pytest.mark, parts[1]))
