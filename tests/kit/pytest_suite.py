"""A pytest suite (unit, integration, security, resilience) as a run: pytest with the run-record plugin."""

from __future__ import annotations

import subprocess
import sys

from tests.kit import cli, suites
from tests.kit.runrecord import ROOT


def main() -> None:
    run, params = cli.start("unit")
    suite = suites.get(run.data["suite"])
    target = suite["path"] + (f"/{params['part']}" if params.get("part") else "")
    run.progress(current=f"collecting {target}")
    cmd = [sys.executable, "-m", "pytest", target, "-p", "tests.kit.pytest_record", "-p", "no:cacheprovider", "-q",
           "-o", "console_output_style=classic", "-rfE"]
    if params.get("match"):
        cmd += ["-k", params["match"]]
    code = subprocess.call(cmd, cwd=ROOT)
    # pytest's own record is final unless it never started (bad path, import error before the plugin loaded)
    data = run._read() or {}
    if data.get("status") in (None, "running", "queued"):
        run.data = data or run.data
        run.finish("error" if code not in (0, 5) else "passed", error=f"pytest exit code {code}" if code not in (0, 5) else "")


if __name__ == "__main__":
    main()
