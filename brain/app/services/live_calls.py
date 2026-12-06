"""Live voice calls in this process, by session id, whichever voice engine carries them.

Two engines can carry a call: the built-in one (`app/voice/session.py`, WebSocket `/v1/voice/stream`) and the Pipecat
service (`pipecat/`, which reaches the brain over `/v1/voice/link`). Both register here, so the agent desk can see a
live call, bridge a person's audio into it and end it, without knowing which engine runs it. Kept outside `app/voice/`
so either engine can be removed without breaking the desk.

A live call object has: `session_id`, `closed` (asyncio.Event), `handoff` (dict or None), `mode` ("ai" | "hold" |
"human"), `async close(reason)`, `async connect_agent(name, sink)` and `agent_audio(pcm)`.
"""

LIVE_SESSIONS: dict[str, object] = {}
