"""`python -m pipecat_agent`: the Pipecat engine on its own (standalone.py). Normally it runs inside the brain."""

import uvicorn

from pipecat_agent.config import get_settings
from pipecat_agent.standalone import create_app

if __name__ == "__main__":
    s = get_settings()
    uvicorn.run(create_app(), host=s.host, port=s.port, log_level="warning", timeout_graceful_shutdown=300)
