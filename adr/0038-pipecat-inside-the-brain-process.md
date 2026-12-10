# ADR-0038: The Pipecat voice engine runs inside the brain process

- **Status:** Proposed
- **Date:** 2026-12-10
- **Deciders:** project owner
- **Supersedes:** the "own venv and process" part of ADR 0034 (the brain link it chose stays)

## Context

ADR 0034 built Pipecat as a second voice engine in its own folder, venv and process (`pipecat/`, port 8100). It is
now the default engine (`VOICE_ENGINE=pipecat`) and it answers phone calls from the media gateway (ADR 0037). As its
own service it needs its own image, compose service, EKS Deployment, Service, health checks and IAM. The owner does
not have time to deploy and run a second service for UAT, and EKS had no Pipecat manifest at all, so UAT would have
run only the built-in engine.

The one blocker to sharing a venv was protobuf: pipecat-ai 1.17 needs protobuf below 7, and the brain's lock had
7.36.2 only by accident. Nothing in the brain needs protobuf 7. Pipecat 1.17 also runs on Python 3.14 (the office
laptop), so no Python change is needed.

## Decision

Move the engine into the brain as its own package, `brain/pipecat_agent/` (not `pipecat/`: that name would hide the
pipecat-ai library). The brain includes its router under `/api/v1/pipecat` (`health`, `offer`, `livekit/webhook`).

Keep it loosely coupled:
- it imports nothing from `app/`; it still reaches the conversation only over the brain link
  (`WS /api/v1/voice/link`), now on loopback to the same server (`PIPECAT_BRAIN_URL`, default `http://127.0.0.1:8000`);
- its settings are its own (`PIPECAT_*`, plus the shared names), read from `brain/.env`;
- if it fails to import, the brain starts without it and the console falls back to the built-in engine.

The same package can also run on its own, as a **second container in the brain's pod** (`python -m pipecat_agent`,
port 8100, same image): the brain then runs with `PIPECAT_IN_BRAIN=false` and the load balancer sends
`/api/v1/pipecat/*` to port 8100. The paths are the same, so the UI and the gateway don't change. EKS has both:
`deploy/eks` (inside the brain, the default) and the overlay `deploy/eks-pipecat-sidecar`.

One requirements file and one image: `pipecat-ai[sarvam,silero,webrtc,websocket,groq,livekit]==1.17.0` and
`protobuf==6.33.6` in `brain/requirements.txt` (and `pyproject.toml` for the office laptop's `pip install -e .`).

## Consequences

- One service to deploy: compose loses its `pipecat` service; EKS needs nothing new for the engine. The gateway's
  webhook now goes to the brain (`:8000/api/v1/pipecat/livekit/webhook`).
- Splitting it out again is a move, not a rewrite: the link protocol is unchanged.
- Inside the brain, a crash in native audio code (WebRTC, ONNX) takes the brain down with it, and "Pipecat down" means
  the brain is down, so the built-in fallback no longer covers that case. The sidecar option removes this: only its
  container restarts. Pick it if calls show crashes or CPU contention.
- Pipecat's audio work shares the brain's CPU and GIL; a large PDF upload during a call can add jitter.
  Not measured yet.
- The brain image grows by the Pipecat packages (aiortc, livekit, onnxruntime were mostly there already).
- Browser WebRTC calls into a pod still need UDP reachability (unchanged by this ADR); phone calls go through the
  gateway and are not affected.

## Alternatives

| Option | Why not |
|---|---|
| Keep the separate service | A second deployment the owner can't take on now |
| Mount Pipecat's own FastAPI app with `app.mount` | Mounted apps don't run their own shutdown, and they skip the brain's CORS and middleware; a router is simpler |
| Run it as a second process in the same container | Two processes to supervise in one container; the second container in the pod (kept as an option) does the same job with Kubernetes restarting it |
