"""Request-level helpers shared by routers."""

import asyncio

from fastapi import HTTPException, Request, WebSocket

from app.container import Container


def container(request: Request) -> Container:
    return request.app.state.container


async def require_session(request: Request) -> None:
    """The opaque capability is issued once at creation; knowing a UUID grants no access."""
    c = container(request)
    if not c.settings.session_tokens_required:
        return
    sid = request.path_params.get("session_id")
    if not sid and request.method == "POST":
        if "application/json" in request.headers.get("content-type", ""):
            try:
                body = await request.json()
            except ValueError:
                return  # FastAPI returns the schema error without echoing its input
            sid = body.get("session_id") if isinstance(body, dict) else None
        elif "multipart/form-data" in request.headers.get("content-type", ""):
            sid = (await request.form()).get("session_id")
    if sid and not await asyncio.to_thread(c.traces.owns_session, str(sid), request.headers.get("x-session-token", "")):
        raise HTTPException(403, "session access denied")


def socket_origin_allowed(ws: WebSocket) -> bool:
    """Reject cross-origin browser sockets; network access is restricted by the deployment boundary."""
    settings = ws.app.state.container.settings
    origin = ws.headers.get("origin")
    allowed = {o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()}
    if origin:
        allowed.add(str(ws.url).replace("ws://", "http://").replace("wss://", "https://").split("/api/", 1)[0])
        if origin.rstrip("/") not in allowed:
            return False
    return True
