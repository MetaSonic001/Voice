"""pytest plugin for the catalogue: after collection, writes every test's id, name, group, docstring and markers to
CATALOGUE_OUT (JSON). Used by tests/kit/catalogue.py with --collect-only."""

from __future__ import annotations

import inspect
import json
import os


def pytest_collection_finish(session):
    out = os.environ.get("CATALOGUE_OUT")
    if not out:
        return
    rows = []
    for item in session.items:
        fn = getattr(item, "function", None)
        doc = inspect.getdoc(fn) if fn else ""
        path = item.nodeid.split("::", 1)[0].replace("\\", "/")
        name = item.nodeid.split("::", 1)[1] if "::" in item.nodeid else item.nodeid
        module_doc = (inspect.getdoc(item.module) or "").split("\n", 1)[0] if getattr(item, "module", None) else ""
        rows.append({"id": item.nodeid, "name": name, "group": path.removeprefix("tests/").removesuffix(".py"),
                     "doc": (doc or "").split("\n\n", 1)[0][:400], "file_doc": module_doc[:300],
                     "tags": sorted({m.name for m in item.iter_markers()} - {"parametrize", "asyncio", "usefixtures"})})
    with open(out, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
