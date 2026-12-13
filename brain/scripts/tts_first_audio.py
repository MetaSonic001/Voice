"""Sarvam's WebSocket TTS timed alone, the way the built-in engine calls it: one open socket, one sentence at a time.
Prints how long each sentence takes from sending the text to the first audio bytes back (no browser, no WebRTC,
no brain). Compare with Pipecat's own number for the same service (PIPECAT_LOG_LEVEL=DEBUG: "SarvamTTSService TTFB").

    python scripts/tts_first_audio.py                    # 5 rounds, min_buffer_size 50 (today's setting)
    python scripts/tts_first_audio.py --min-buffer 30    # the same with Sarvam's suggested 30

Uses SARVAM_API_KEY from .env (never printed). Costs a few seconds of Sarvam TTS.
"""
from __future__ import annotations

import asyncio
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from brain/: python scripts/tts_first_audio.py

from app.config import get_settings
from app.container import build_sarvam_tts

SENTENCES = [
    ("en", "Sure, let me check that."),  # short: under 50 characters
    ("en", "The minimum balance for a regular savings account is ten thousand rupees."),
    ("hi", "जी, मैं देख लेती हूँ।"),
    ("hi", "सेविंग्स अकाउंट में न्यूनतम बैलेंस दस हज़ार रुपये है।"),
]


async def main(rounds: int, min_buffer: int | None) -> None:
    s = get_settings()
    tts = build_sarvam_tts(s, s.sarvam_tts_model, websocket=True)
    if min_buffer is not None:
        base = tts.config
        tts.config = lambda language: {**base(language), "min_buffer_size": min_buffer}
    session = tts.open_session()
    await session.connect()  # as in a call: the socket is open before the first sentence
    times: dict[str, list[float]] = {}
    try:
        for _ in range(rounds):
            for lang, text in SENTENCES:
                t = time.perf_counter()
                first = None
                async for _pcm in session.stream(text, lang):
                    if first is None:
                        first = (time.perf_counter() - t) * 1000
                times.setdefault(f"{lang} {len(text):3} chars", []).append(first or 0)
    finally:
        await session.close()
    print(f"model {s.sarvam_tts_model}, min_buffer_size {min_buffer or 50}, {rounds} rounds; ms to first audio:")
    for name, xs in times.items():
        print(f"  {name}: median {statistics.median(xs):.0f}  all {[round(x) for x in xs]}")


if __name__ == "__main__":
    args = sys.argv[1:]
    mb = int(args[args.index("--min-buffer") + 1]) if "--min-buffer" in args else None
    asyncio.run(main(5, mb))
