# syntax=docker/dockerfile:1
#
# The Pipecat voice service (pipecat/): WebRTC calls in, Sarvam realtime STT and WebSocket TTS, Silero, Smart Turn v3,
# and the brain over WS /api/v1/voice/link. Its own image because Pipecat needs protobuf < 7 and the brain pins 7.
# The same image runs the engine comparison (voicetest/run.py), which needs the same audio and WebRTC packages.
#
# Build from the repository root:   docker build -f pipecat/Dockerfile -t au-pipecat .
# Settings are environment variables (the brain's names, plus PIPECAT_*; see pipecat/README.md). Nothing secret is
# baked in. Silero and Smart Turn v3 are bundled inside the pipecat-ai package: nothing is downloaded at start.

ARG PYTHON_IMAGE=python:3.12-slim-bookworm

# 1. Build: Python packages at the exact versions in requirements-lock.txt
FROM ${PYTHON_IMAGE} AS build
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
COPY scripts/install_corporate_ca.sh /usr/local/bin/install-corporate-ca
RUN --mount=type=secret,id=corporate_ca sh /usr/local/bin/install-corporate-ca
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
RUN python -m venv /app/.venv
ENV PATH="/app/.venv/bin:${PATH}" \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
# The direct packages (requirements.txt), at the exact versions tested (requirements-lock.txt as constraints; the
# optional RNNoise packages in the lock file are not installed).
COPY pipecat/requirements.txt pipecat/requirements-lock.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt -c requirements-lock.txt
COPY pipecat/voice_agent ./voice_agent

# 2. Run: a non-root user
FROM ${PYTHON_IMAGE} AS runtime
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app /app
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIPECAT_HOST=0.0.0.0 \
    PIPECAT_PORT=8100 \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt

# Ensure certifi (used by edge-tts / aiohttp) includes the corporate CA bundle
RUN cp /etc/ssl/certs/ca-certificates.crt "$(python -c 'import certifi; print(certifi.where())')"

USER app
EXPOSE 8100
# GET /health answers once the service is up (a few seconds: no models to load beyond the bundled ONNX ones).
CMD ["python", "-m", "voice_agent"]
