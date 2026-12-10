"""Where the Pipecat engine runs (ADR 0038). Inside the brain (default): the brain serves its routes and the engine's
own link client reaches the conversation over the brain link on the same server. As a second container in the pod
(PIPECAT_IN_BRAIN=false + `python -m pipecat_agent`): the brain leaves the routes out, and the standalone server
serves the same paths and reaches the brain over a real socket."""

import asyncio
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager

import pytest
import uvicorn
from fastapi.testclient import TestClient

from app.main import create_app
from pipecat_agent.brain_link import BrainLink
from pipecat_agent.config import load
from pipecat_agent.standalone import create_app as create_standalone


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextmanager
def _serve(app):
    """An app on a real port (the engine connects over a real socket, as in production)."""
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(10)


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def brain(container, monkeypatch):
    """A function that serves the real brain; in_brain=False is the brain container of the two-container pod."""
    # no review of these calls: the fake LLM's judge reply would sit in the shared database for later review tests
    monkeypatch.setattr(container.settings, "judge_mode", "off")
    on_live = container.releases.on_live  # a server's start hooks it to its own loop: put the session's back after

    @contextmanager
    def serve(in_brain: bool = True):
        monkeypatch.setattr(container.settings, "pipecat_in_brain", in_brain)
        with _serve(create_app(container)) as url:
            yield url

    yield serve
    container.releases.on_live = on_live


def test_the_brain_serves_the_pipecat_routes(client):
    health = client.get("/api/v1/pipecat/health")
    assert health.status_code == 200 and health.json()["engine"] == "pipecat"
    assert client.post("/api/v1/pipecat/offer", json={}).status_code == 400  # not an offer: refused, no call started


def test_the_engine_talks_to_this_brain_over_its_own_link(brain):
    with brain() as url:
        async def call():
            link = BrainLink(load(brain_url=url).link_url)
            ready = await link.start(language="en")
            events = [e async for e in link.turn("What is the minimum balance for a savings account?")]
            await link.close("test over")
            return ready, events

        ready, events = asyncio.run(asyncio.wait_for(call(), 60))
    assert ready["session_id"] and ready["greeting"]["text"]
    kinds = [e["kind"] for e in events]
    assert "understood" in kinds and "sentence" in kinds and kinds[-1] == "done"
    assert any(e.get("text") for e in events if e["kind"] == "sentence")


def test_two_containers_brain_leaves_the_routes_to_the_sidecar(brain, monkeypatch):
    with brain(in_brain=False) as brain_url:
        assert _get(f"{brain_url}/api/v1/pipecat/health")[0] == 404  # not served by the brain container
        monkeypatch.setenv("PIPECAT_BRAIN_URL", brain_url)
        monkeypatch.setenv("PIPECAT_CORS_ORIGINS", "")
        with _serve(create_standalone()) as engine_url:
            # the same paths as inside the brain, so the UI and the gateway need no change
            status, health = _get(f"{engine_url}/api/v1/pipecat/health")
            assert status == 200 and health["engine"] == "pipecat"
            assert _get(f"{engine_url}/health/ready") == (200, {"status": "ready"})  # the brain answers
            # a call's link from the engine's side reaches this brain (what /offer does before any audio)
            async def call():
                link = BrainLink(load().link_url)
                ready = await link.start(language="en")
                await link.close("test over")
                return ready
            assert asyncio.run(asyncio.wait_for(call(), 30))["session_id"]
        assert _get(f"{brain_url}/health")[0] == 200


def test_sidecar_is_not_ready_without_the_brain(monkeypatch):
    monkeypatch.setenv("PIPECAT_BRAIN_URL", f"http://127.0.0.1:{_free_port()}")  # nothing listens there
    with TestClient(create_standalone()) as c:
        assert c.get("/health").status_code == 200  # alive: no restart
        assert c.get("/health/ready").status_code == 503  # but no calls routed to it
        assert c.post("/api/v1/pipecat/offer", json={}).status_code == 400
