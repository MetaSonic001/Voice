"""The Testing page's API (ADR 0039): suites, runs, results, logs, history, starting and stopping runs, drafts.

Read routes always work (they read <data_dir>/testruns and the engine test's <data_dir>/voicetest). Starting a run
needs TEST_RUNNER=local or queue; it is off by default and in UAT. Like /voicetest and the call audit, keep these routes
on the trusted network: run logs and engine-test recordings are test-call data from the mock bank.
"""

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from app.api.deps import container
from app.container import Container
from app.services.testing import Testing, TestingError

router = APIRouter(prefix="/v1/testing", tags=["testing"])


def _t(c: Container) -> Testing:
    return Testing(c.settings)


async def _do(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except TestingError as e:
        raise HTTPException(e.status, str(e)) from None


class StartRun(BaseModel):
    suite: str = Field(max_length=40)
    params: dict = Field(default_factory=dict)
    confirm_cost: bool = False  # required when the run makes real paid calls


@router.get("")
async def info(c: Container = Depends(container)):
    """Whether runs can be started here (TEST_RUNNER), and every suite with its options and cost."""
    return await _do(_t(c).info)


@router.get("/catalogue")
async def catalogue(c: Container = Depends(container)):
    """Every test in every suite, without running anything (built by `python -m tests catalogue`)."""
    return await _do(_t(c).catalogue)


@router.post("/catalogue/refresh")
async def refresh_catalogue(c: Container = Depends(container)):
    return await _do(_t(c).refresh_catalogue)


@router.get("/runs")
async def runs(suite: str | None = None, limit: int = 200, c: Container = Depends(container)):
    """Runs, newest first (engine-test runs from before the Testing page included, as suite voice-engine)."""
    return await _do(_t(c).runs, suite, max(1, min(limit, 1000)))


@router.post("/runs", status_code=201)
async def start(body: StartRun, c: Container = Depends(container)):
    """Ask for a run. 403 when TEST_RUNNER=off; 409 when a paid run is not confirmed or another run is going."""
    return await _do(_t(c).start, body.suite, body.params, body.confirm_cost)


@router.get("/runs/{run_id}")
async def run(run_id: str, c: Container = Depends(container)):
    """One run with every item."""
    return await _do(_t(c).run, run_id)


@router.get("/runs/{run_id}/log", response_class=PlainTextResponse)
async def log(run_id: str, c: Container = Depends(container)):
    """The end of what the run printed (last 200 KB)."""
    return await _do(_t(c).log, run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel(run_id: str, c: Container = Depends(container)):
    return await _do(_t(c).cancel, run_id)


@router.get("/history")
async def history(suite: str, item: str, c: Container = Depends(container)):
    """One test across its suite's last 30 runs, newest first."""
    return await _do(_t(c).history, suite, item)


@router.get("/drafts")
async def drafts(c: Container = Depends(container)):
    """Conversation tests added on the page (run them as the pack 'drafts'; a developer moves good ones into git)."""
    return await _do(_t(c).drafts)


@router.post("/drafts", status_code=201)
async def save_draft(item: dict, c: Container = Depends(container)):
    return await _do(_t(c).save_draft, item)


@router.delete("/drafts/{item_id}")
async def delete_draft(item_id: str, c: Container = Depends(container)):
    await _do(_t(c).delete_draft, item_id)
    return {"deleted": item_id}
