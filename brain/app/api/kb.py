"""The KB page: uploads of many files (receive, check, decide, start, review), progress, and the documents list (ADR 0047).
Single documents are in api/documents.py."""

import asyncio
import json
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import container
from app.container import Container
from app.services.documents import DocumentError

router = APIRouter(prefix="/v1/kb", tags=["knowledge base"])


@router.get("/status")
def status(c: Container = Depends(container)):
    return c.kb.status()


@router.get("/kinds")
def kinds(c: Container = Depends(container)):
    return c.kb.kinds()


@router.get("/documents")
def documents(q: str = "", kind: str = "", state: str = "", upload: str = "", offset: int = 0, limit: int = 50, c: Container = Depends(container)):
    return c.kb.documents_page(q, kind, state, upload, offset, limit)


class Bulk(BaseModel):
    action: Literal["enable", "disable", "retry"]
    ids: list[str] | None = Field(None, max_length=5000)
    kind: str = ""
    state: str = ""


@router.post("/documents/bulk")
def bulk(body: Bulk, c: Container = Depends(container)):
    return {"changed": c.kb.bulk(body.action, ids=body.ids, kind=body.kind, state=body.state)}


@router.get("/documents/{doc_id}/cleaning")
def cleaning(doc_id: str, c: Container = Depends(container)):
    return c.documents.cleaning(doc_id)


class Pause(BaseModel):
    paused: bool


@router.post("/pause")
def pause(body: Pause, c: Container = Depends(container)):
    c.worker.paused = body.paused
    return {"paused": c.worker.paused}


@router.get("/vectors")
def vectors(c: Container = Depends(container)):
    return Response(c.uploads.export_vectors(), media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="kb-vectors.npz"'})


class NewUpload(BaseModel):
    name: str = Field("Upload", max_length=300)


@router.post("/uploads", status_code=201)
def open_upload(body: NewUpload, c: Container = Depends(container)):
    return {"id": c.uploads.open(body.name)}


@router.post("/uploads/{upload_id}/files", status_code=201)
async def add_files(upload_id: str, files: list[UploadFile] = File(...), paths: str = Form("[]", description="JSON list: each file's path in its folder"),
                    c: Container = Depends(container)):
    try:
        names = json.loads(paths)
    except ValueError:
        raise DocumentError("paths must be a JSON list") from None
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise DocumentError("paths must be a JSON list of names")
    batch = []
    for i, f in enumerate(files):
        limit = c.settings.max_archive_mb if (f.filename or "").lower().endswith((".zip", ".npz")) else c.settings.max_upload_mb
        if f.size and f.size > limit * 1024 * 1024:
            raise DocumentError(f"{f.filename} is larger than {limit} MB", 413)
        batch.append(((names[i] if i < len(names) else "") or f.filename or "file", await f.read()))
    return {"received": await asyncio.to_thread(c.uploads.receive, upload_id, batch)}


@router.post("/uploads/{upload_id}/check")
def check(upload_id: str, c: Container = Depends(container)):
    c.uploads.close(upload_id)
    return {"checking": True}


@router.get("/uploads/{upload_id}")
def upload(upload_id: str, c: Container = Depends(container)):
    return c.kb.upload(upload_id)


@router.get("/uploads/{upload_id}/files")
def upload_files(upload_id: str, status: str = "", kind: str = "", folder: str | None = None, suggestion: str = "", q: str = "", offset: int = 0,
                 limit: int = 50, c: Container = Depends(container)):
    return c.kb.upload_files(upload_id, status=status, kind=kind, folder=folder, suggestion=suggestion, q=q, offset=offset, limit=limit)


@router.get("/files/{file_id}/preview")
def preview(file_id: str, c: Container = Depends(container)):
    return c.uploads.preview(file_id)


class Decision(BaseModel):
    decision: Literal["use", "separate", "leave"] | None = None
    ids: list[str] | None = Field(None, max_length=5000)
    kind: str | None = None
    folder: str | None = None
    suggestion: str | None = None
    as_is: bool | None = None  # keep the text exactly as it is in the file (sent on its own, without a decision)


@router.post("/uploads/{upload_id}/decide")
def decide(upload_id: str, body: Decision, c: Container = Depends(container)):
    return {"changed": c.uploads.decide(upload_id, **body.model_dump())}


class Start(BaseModel):
    review_first: bool = False


@router.post("/uploads/{upload_id}/start")
def start(upload_id: str, body: Start, c: Container = Depends(container)):
    c.uploads.start(upload_id, body.review_first)
    return {"started": True}


@router.delete("/uploads/{upload_id}")
def discard(upload_id: str, c: Container = Depends(container)):
    c.uploads.discard(upload_id)
    return {"discarded": True}


@router.get("/uploads/{upload_id}/review")
def review(upload_id: str, c: Container = Depends(container)):
    return c.kb.review(upload_id)


@router.post("/uploads/{upload_id}/live")
def put_live(upload_id: str, c: Container = Depends(container)):
    return {"live": c.uploads.put_live(upload_id)}
