import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voice_agent import logs  # noqa: E402

logs.setup("WARNING")
