import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # brain/: the pipecat_agent package

from pipecat_agent import logs  # noqa: E402

logs.setup("WARNING")
