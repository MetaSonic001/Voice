"""Logging for the Pipecat service, with the brain's privacy rules.

Pipecat logs through loguru and, at DEBUG level, writes every transcript ("Transcription: [...]") and every spoken
sentence. Those can hold account numbers, phone numbers or a code read out by mistake. So:
- the level is INFO unless PIPECAT_LOG_LEVEL says otherwise;
- every line, at every level, goes through `redact()`: runs of 4 or more digits (codes, card, account and phone
  numbers) and e-mail addresses are masked before anything is written;
- keypad digits are never logged by our code at all (the brain does the check; see turn_taker.py), and Pipecat's own
  lines about keypad tones (the LiveKit transport writes each phone digit at DEBUG) are dropped at every level.
"""

import re
import sys

from loguru import logger

_DIGITS = re.compile(r"(?<!\w)(?:\d[\s-]?){4,}\d?(?!\w)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def redact(text: str) -> str:
    return _EMAIL.sub("[email]", _DIGITS.sub("[number]", text))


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
