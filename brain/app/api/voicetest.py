"""Voice engine comparison results (read only), for the UI's /voicetest page.

voicetest/run.py (repo root) replays the same recorded calls into the three voice set-ups and writes each run to
<data_dir>/voicetest/<tag>/: meta.json, summary.json, report.md, runs.jsonl and wav/ (stereo: caller left, agent
right). This router only reads those files. The recordings are of test calls with the mock bank, but they are still
call audio, so the routes need X-API-Key whenever API_KEY is set, like the call audit.
"""

import asyncio
import json
import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.api.deps import container, require_key
from app.container import Container

router = APIRouter(prefix="/v1/voicetest", tags=["voicetest"], dependencies=[Depends(require_key)])
_TAG = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_WAV = re.compile(r"^[A-Za-z0-9_.-]{1,120}\.wav$")


def _root(c: Container) -> Path:
    return Path(c.settings.data_dir) / "voicetest"


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _folder(c: Container, tag: str) -> Path:
    if not _TAG.match(tag) or tag.startswith("."):
        raise HTTPException(404, "run not found")
    folder = _root(c) / tag
    if not folder.is_dir():
        raise HTTPException(404, "run not found")
    return folder


def _list(root: Path) -> list[dict]:
    if not root.is_dir():
        return []
    rows = []
    for folder in root.iterdir():
        if not folder.is_dir() or not _TAG.match(folder.name):
            continue
        meta = _read(folder / "meta.json") or {}
        summary = _read(folder / "summary.json") or {}
        if not meta and not summary:
            continue
        rows.append({"tag": folder.name, "started": meta.get("started"), "finished": meta.get("finished"),
                     "note": meta.get("note") or "", "calls": len(meta.get("calls") or []), "repeat": meta.get("repeat"),
                     "variants": [{"key": k, "label": v.get("label", k)} for k, v in (meta.get("variants") or {}).items()],
                     "winner": (summary.get("verdict") or {}).get("winner"),
                     "turns": (summary.get("verdict") or {}).get("turns_measured")})
    return sorted(rows, key=lambda r: r.get("started") or "", reverse=True)


@router.get("/runs")
async def runs(c: Container = Depends(container)):
    """Every comparison run, newest first."""
    return await asyncio.to_thread(_list, _root(c))


@router.get("/runs/{tag}")
async def run(tag: str, c: Container = Depends(container)):
    """One run: per-variant numbers, the verdict, and every call turn by turn (summary.json)."""
    folder = _folder(c, tag)
    summary = await asyncio.to_thread(_read, folder / "summary.json")
    if summary is None:
        raise HTTPException(409, "this run has no summary yet (it may still be starting)")
    return summary


@router.get("/runs/{tag}/audio/{name}")
def audio(tag: str, name: str, c: Container = Depends(container)):
    """One call's recording: stereo WAV, left = the caller as sent, right = the agent as the caller heard it."""
    folder = _folder(c, tag)
    if not _WAV.match(name):
        raise HTTPException(404, "recording not found")
    path = (folder / "wav" / name).resolve()
    if path.parent != (folder / "wav").resolve() or not path.is_file():
        raise HTTPException(404, "recording not found")
    return FileResponse(path, media_type="audio/wav")
