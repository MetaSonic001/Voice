"""python -m voice_agent  ->  the Pipecat voice service on PIPECAT_HOST:PIPECAT_PORT (default 127.0.0.1:8100)."""

import uvicorn

from voice_agent.config import get_settings

if __name__ == "__main__":
    s = get_settings()
    uvicorn.run("voice_agent.server:app", host=s.host, port=s.port, log_level="warning")
