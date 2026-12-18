"""Logging for the Pipecat service, with the brain's privacy rules.

Pipecat logs through loguru and, at DEBUG level, writes every transcript ("Transcription: [...]") and every spoken
sentence. Those can hold account numbers, phone numbers or a code read out by mistake. So:
- the level is INFO unless PIPECAT_LOG_LEVEL says otherwise;
- every line, at every level, goes through `redact()`: runs of 4 or more digits (codes, card, account and phone
  numbers) and e-mail addresses are masked before anything is written. Measurements named by their key or unit
  ("pipeline_ms': 6123", "16000 Hz"), session ids and timestamps are kept;
- keypad digits are never logged by our code at all (the brain does the check; see turn_taker.py), and Pipecat's own
  lines about keypad tones (the LiveKit transport writes each phone digit at DEBUG) are dropped at every level.
"""

import re
import sys

from loguru import logger

_DIGITS = re.compile(r"(?<!\w)(?:\d[\s-]?){4,}\d?(?!\w)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Left as they are, never personal data (call b7f369eb, 18 Dec: "call set up" printed "'pipeline_ms': [number]"):
# - a measurement named by its key: 'pipeline_ms': 6123, total_ms=7237, sample_rate=16000, port: 54702;
# - a measurement with its unit: 16000 Hz, 244692 bytes;
# - ids: a UUID (a session id) and a date with a time.
_KEPT = re.compile(
    r"(\b\w*(?:_ms|_s|_sec|_bytes|_rate|_hz|_frames|_count|_chars|_tokens|_size|_len|port)['\"]?\s*[:=]\s*-?\d+(?:\.\d+)?"
    r"|\b\d+(?:\.\d+)?\s?(?-i:Hz|kHz|bytes)\b"  # not "ms": "my PIN is 1234 Ms ..." must stay masked
    r"|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"
    r"|\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)", re.I)


def redact(text: str) -> str:
    parts = _KEPT.split(text)
    for i in range(0, len(parts), 2):  # odd parts are kept
        parts[i] = _EMAIL.sub("[email]", _DIGITS.sub("[number]", parts[i]))
    return "".join(parts)


def _patch(record) -> None:
    record["message"] = redact(record["message"])
    if record["exception"] is not None:
        record["extra"]["redacted"] = True


def keep(record) -> bool:
    """False for any line about keypad tones: a code typed on a phone arrives one digit per DTMF event."""
    return "dtmf" not in record["message"].lower()


def setup(level: str = "INFO") -> None:
    logger.remove()
    logger.configure(patcher=_patch)
    logger.add(sys.stderr, level=level.upper(), backtrace=False, diagnose=False, filter=keep,
               format="<green>{time:HH:mm:ss.SSS}</green> {level: <7} <cyan>{name}</cyan> {message}")
