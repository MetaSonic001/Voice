"""Pipecat test set-up: quiet logs. Imported by the Pipecat folders' conftest.py (brain/ is on the path from pytest.ini)."""

from pipecat_agent import logs

logs.setup("WARNING")
