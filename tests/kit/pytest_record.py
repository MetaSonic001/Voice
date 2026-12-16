"""pytest plugin: writes each test's result into the run record as it finishes (ADR 0039).

Loaded by the runner with `-p tests.kit.pytest_record` and RUN_DIR set; does nothing without RUN_DIR, so a plain
`pytest` run is unchanged. Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path

from tests.kit.runrecord import Run

_run: Run | None = None
_done = 0


def _group(nodeid: str) -> str:
    """tests/integration/brain/test_api_flow.py::test_x -> integration/brain/test_api_flow"""
    path = nodeid.split("::", 1)[0].replace("\\", "/")
    return path.removeprefix("tests/").removesuffix(".py")


def pytest_configure(config):
    global _run
    folder = os.environ.get("RUN_DIR")
    if not folder or config.option.collectonly:
        return
    d = Path(folder)
    _run = Run(os.environ.get("RUN_SUITE", "pytest"), os.environ.get("RUN_TITLE", "pytest"),
               run_id=d.name, results=d.parent)


def pytest_collection_finish(session):
    if _run:
        _run.progress(done=0, total=len(session.items), current="collected")


def pytest_runtest_logreport(report):
    global _done
    if not _run:
        return
    # one row per test: the call phase, or the setup phase when it failed or was skipped there
    if report.when == "call" or (report.when == "setup" and (report.failed or report.skipped)):
        status = "passed" if report.passed else "skipped" if report.skipped else "failed" if report.when == "call" else "error"
        message = ""
        if report.failed:
            message = str(report.longrepr)[-3000:]
        elif report.skipped and isinstance(report.longrepr, tuple):
            message = str(report.longrepr[2])
        name = report.nodeid.split("::", 1)[1] if "::" in report.nodeid else report.nodeid
        _run.item(report.nodeid, status, name=name, group=_group(report.nodeid), duration_ms=report.duration * 1000,
                  message=message)
        _done += 1
        _run.progress(done=_done, current=report.nodeid)
        if _run.cancelled():
            raise KeyboardInterrupt("cancelled from the Testing page")


def pytest_sessionfinish(session, exitstatus):
    if _run:
        code = int(exitstatus)
        _run.data.setdefault("metrics", {})["exit_code"] = code
        if _run.cancelled():
            _run.finish("cancelled")
        elif code in (2, 3, 4):  # interrupted, internal error, usage error: the counts are not the whole story
            _run.finish("error", error=f"pytest stopped with exit code {code}: see the log")
        else:
            _run.finish()
