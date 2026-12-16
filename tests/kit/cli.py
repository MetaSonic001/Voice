"""What every suite module shares: its command line (--run-dir, --suite, --params) and its run record."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tests.kit import suites
from tests.kit.runrecord import RESULTS, Run, new_id


def start(default_suite: str, argv: list[str] | None = None) -> tuple[Run, dict]:
    """Parse the suite module's arguments and open its run record. Run directly (`python -m tests.load.run
    --params '{"steps": "1,2"}'`), it writes a new run under TESTRUNS_DIR like the runner does."""
    p = argparse.ArgumentParser()
    p.add_argument("--run-dir", default="")
    p.add_argument("--suite", default=default_suite)
    p.add_argument("--params", default="{}", help="JSON: the suite's options (tests/suites.yaml)")
    a = p.parse_args(argv)
    suite = suites.get(a.suite)
    params = suites.clean_params(suite, json.loads(a.params or "{}"))
    folder = Path(a.run_dir) if a.run_dir else RESULTS / new_id(a.suite)
    run = Run(a.suite, suite["title"], params, run_id=folder.name, results=folder.parent)
    return run, params
