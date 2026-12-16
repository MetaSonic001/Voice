"""Folders the tests use. The repository root is two levels up from here; the brain is ROOT / "brain"."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRAIN = ROOT / "brain"
SAMPLE_DIR = ROOT / "Sample Questions"
KB_DIR = SAMPLE_DIR / "Knowledge Base"
VOICE_ENGINE = ROOT / "tests" / "voice" / "engine"
PACKS = ROOT / "tests" / "conversation" / "packs"
