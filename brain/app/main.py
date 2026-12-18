"""FastAPI app: lifespan wiring, request ids, access logs, metrics and error mapping."""

import asyncio
import logging
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import auth, calls, content, conversation, desk, documents, ops, testing, voicetest
from app.config import get_settings
from app.container import Container, build
from app.logs import log, request_id, setup_logging
from app.metrics import REQUEST_SECONDS, REQUESTS
from app.services import content as catalogue
from app.services.documents import DocumentError

logger = logging.getLogger("app.http")


def create_app(container: Container | None = None) -> FastAPI:
    settings = container.settings if container else get_settings()
    setup_logging(settings.log_level, settings.log_dir, settings.log_console)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.container = container or build(settings)
        log(logger, "brain settings in use", llm=settings.llm_provider, stt=settings.stt_provider, rerank=settings.rerank,
            pii_guard=settings.pii_guard, search_threads=settings.search_threads, search_timeout_s=settings.search_timeout_s,
            turn_completion=settings.turn_completion, voice_engine=settings.voice_engine)
        warm = None
        c = app.state.container
        if c.voice:  # synthesise the greeting and fixed lines in the background so they play instantly
            warm = asyncio.create_task(c.voice.phrases.warm())
            if c.releases:  # a release that goes live later (or a canary live now) gets its own fixed lines ready too
                loop = asyncio.get_running_loop()
                c.releases.on_live = lambda catalogs: [asyncio.run_coroutine_threadsafe(c.voice.phrases.warm(cat), loop)
                                                       for cat in catalogs]
                if catalogue.live()["canary"]:
                    asyncio.create_task(c.voice.phrases.warm(catalogue.live()["canary"]))
        keep_warm = asyncio.create_task(_keep_search_warm(c)) if settings.embed_keep_warm_s > 0 else None
        yield
        if keep_warm:
            keep_warm.cancel()
        if app.state.pipecat_shutdown:  # end the Pipecat engine's live calls before the brain they talk to goes
            await app.state.pipecat_shutdown()
        if warm and not warm.done():
            warm.cancel()
        if container is None:  # tests manage their own container
            await app.state.container.close()

    app = FastAPI(title="AU SFB Brain", version="0.1.0", lifespan=lifespan,
                  description="AU SFB voice agent: general questions (MVP 1) and verified personal questions (MVP 2), by text or voice.")

    limiter = RateLimiter(settings.rate_limit_per_min)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        request_id.set(rid)
        if request.url.path.startswith(LIMITED_PATHS) and not limiter.allow(
                request.client.host if request.client else "?"):
            return JSONResponse(status_code=429, content={"detail": "rate limit exceeded"})
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:  # answered here, inside the CORS layer, so a browser sees the error rather than "Failed to fetch"
            logger.exception("unhandled error")
            response = JSONResponse(status_code=500, content={"detail": "internal error", "request_id": rid})
        route = request.scope.get("route")
        route_path = getattr(route, "path", "unmatched")  # route template keeps metric labels bounded
        elapsed = time.perf_counter() - started
        REQUESTS.labels(request.method, route_path, response.status_code).inc()
        REQUEST_SECONDS.labels(route_path).observe(elapsed)
        response.headers["x-request-id"] = rid
        quiet = route_path in ("/metrics", "/health") or (  # health checks every few seconds: log only failures
            route_path in ("/health/ready", "/v1/pipecat/health") and response.status_code < 400)
        if not quiet:
            log(logger, "request", method=request.method,
                path=route_path if route else request.url.path, status=response.status_code, ms=round(elapsed * 1000))
        return response

    @app.exception_handler(DocumentError)
    async def document_error(_: Request, exc: DocumentError):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:  # the browser test UI runs on another port
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "PATCH", "DELETE"],
                           allow_headers=["content-type", "x-session-token", "x-request-id"])

    # Every API route is under /api (/api/v1/...), so one load balancer rule (/api/*) sends the API to the brain and
    # everything else to the UI. Health checks and metrics stay at the root: probes reach the pod directly.
    for module in (documents, conversation, auth, calls, desk, content, voicetest, testing):
        app.include_router(module.router, prefix=API_PREFIX)
    app.include_router(ops.api_router, prefix=API_PREFIX)
    app.include_router(ops.router)
    if settings.voice_enabled:
        from app.api import voice  # imports audio libraries only when voice is on

        app.include_router(voice.router, prefix=API_PREFIX)
    from app.api import voice_link  # calls carried by the Pipecat engine: its side of the brain link

    app.include_router(voice_link.router, prefix=API_PREFIX)
    app.state.pipecat_shutdown = _include_pipecat(app) if settings.pipecat_in_brain else None
    return app


def _warm_once(c: Container) -> bool:
    """One keep-warm round: the search model when it has been idle (Retriever.keep_warm) and, at the same moment, the
    PII model, which runs before every LLM call (an idle office laptop: 2.0-2.3 s on the first turn after idle, vs
    0.04-0.36 s warm, 18 Dec). A fixed text with no personal data. True if it ran."""
    if not c.retriever.keep_warm():
        return False
    masker = getattr(c.conversation, "masker", None)
    if masker is not None:
        masker.mask("warm up")
    return True


async def _keep_search_warm(c: Container) -> None:
    """EMBED_KEEP_WARM_S: wake the search and PII models now and then while nobody is asking (_warm_once)."""
    every = max(10, c.settings.embed_keep_warm_s // 2)
    while True:
        await asyncio.sleep(every)
        try:
            await asyncio.to_thread(_warm_once, c)
        except Exception:  # noqa: BLE001 - a warm-up must never take the brain down
            logger.warning("search keep-warm failed", exc_info=True)


def _include_pipecat(app: FastAPI):
    """The Pipecat voice engine (pipecat_agent/, ADR 0038): browser and phone calls, in this same process. It reaches
    the conversation only through the brain link above, like any other engine. If it cannot load (its packages are
    missing or broken), the brain still starts: the console then falls back to the built-in engine (VOICE_ENGINE).
    PIPECAT_IN_BRAIN=false: not loaded here; it runs as its own container (`python -m pipecat_agent`)."""
    try:
        from pipecat_agent.server import router, shutdown
    except Exception as e:  # noqa: BLE001 - any import failure: run without it rather than not at all
        logger.warning("pipecat engine not loaded; calls use the built-in engine",
                       extra={"data": {"error": f"{type(e).__name__}: {e}"}})
        return None
    app.include_router(router, prefix=API_PREFIX)
    try:  # the first call no longer loads the speech code and models itself (a background thread; nothing kept)
        from pipecat_agent.config import load as _load
        from pipecat_agent.pipeline import start_warm

        start_warm(_load())
    except Exception:  # noqa: BLE001 - warming must never stop the brain
        pass
    try:  # what Pipecat calls will really use (its own defaults differ from the brain's for TURN_COMPLETION)
        from pipecat_agent.config import load

        p = load()
        log(logger, "pipecat settings in use", turn_mode=p.turn_mode, smart_turn_stop_ms=p.smart_turn_stop_ms,
            incomplete_wait_ms=p.incomplete_wait_ms, turn_completion=p.turn_completion, barge_in=p.barge_in,
            noise_filter=p.noise_filter, stt=p.stt_provider, sarvam_stream=p.sarvam_stt_stream)
    except Exception:  # noqa: BLE001 - a log line must never stop the brain
        pass
    return shutdown


API_PREFIX = "/api"
LIMITED_PATHS = tuple(API_PREFIX + p for p in ("/v1/ask", "/v1/search", "/v1/voice", "/v1/auth", "/v1/handoffs"))


class RateLimiter:
    """Sliding one-minute window per client (API key or IP). In production, also limit at the gateway."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, deque] = defaultdict(deque)

    def allow(self, client: str) -> bool:
        if self.per_minute <= 0:
            return True
        now = time.monotonic()
        hits = self._hits[client]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return False
        hits.append(now)
        return True


app = create_app()
