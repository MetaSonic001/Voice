"""The Pipecat engine on its own: a second container in the brain's pod (ADR 0038, deploy/eks-pipecat-sidecar/).

Same image, same routes as inside the brain (/api/v1/pipecat/...), so the UI and the media gateway need no change:
only the load balancer sends /api/v1/pipecat/* to this port. The brain runs with PIPECAT_IN_BRAIN=false, and the
engine reaches it over the brain link on loopback (PIPECAT_BRAIN_URL, default http://127.0.0.1:8000).

    python -m pipecat_agent        (PIPECAT_HOST / PIPECAT_PORT, default 127.0.0.1:8100)
"""

import asyncio
import urllib.request
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from pipecat_agent.config import load


def create_app() -> FastAPI:
    settings = load()
    if settings.use_system_certs:  # before any HTTPS / WSS client exists (Sarvam, Groq): the office proxy's certificates
        import truststore

        truststore.inject_into_ssl()
    from pipecat_agent.server import router, shutdown  # after truststore
    from pipecat_agent.pipeline import start_warm

    start_warm(settings)  # the first call no longer loads the speech code and models itself

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await shutdown()  # end the live calls (a deploy: the pod's grace period lets them finish first)

    app = FastAPI(title="AU voice agent - Pipecat engine", lifespan=lifespan)
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if origins:  # the test UI on another port; none on EKS (one address)
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST", "PATCH"],
                           allow_headers=["content-type"])
    app.include_router(router, prefix="/api")

    # Probes, at the root like the brain's: alive, and ready = the brain it needs answers
    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready():
        def brain_ready() -> bool:
            try:
                with urllib.request.urlopen(f"{settings.brain_url.rstrip('/')}/health/ready", timeout=3) as r:
                    return r.status == 200
            except OSError:
                return False

        if await asyncio.to_thread(brain_ready):
            return {"status": "ready"}
        return JSONResponse({"status": "waiting for the brain"}, status_code=503)

    return app
