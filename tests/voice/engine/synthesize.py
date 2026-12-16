"""Make the caller clips with Edge TTS instead of recording them yourself.

    brain\\.venv\\Scripts\\python voicetest\\synthesize.py              every clip in calls.py that is not there yet
    brain\\.venv\\Scripts\\python voicetest\\synthesize.py --force      make them all again
    brain\\.venv\\Scripts\\python voicetest\\synthesize.py --voices female --only en_stop,hi_ruko

In Docker (the brain image has the same packages):
    docker compose run --rm --no-deps -v "${PWD}/tests/voice/engine:/voicetest" brain python /voicetest/synthesize.py

Writes tests/voice/engine/recordings/<clip>.wav (16 kHz mono), the folder run.py / prepare.py read. Where a script line has
"...", the words before and after are spoken separately and the pause named in the clip's note ("1.5 seconds",
"~1 s") is put between them, so the paused-question tests still get a real pause. The noise beds are not made here
(run.py uses generated noise when noise_tv / noise_office are missing).

Synthetic voices are cleaner and steadier than real callers: good for comparing the engines with each other, not for
absolute numbers. A real recording with the same name always wins if you put it there yourself (see --force).

Needs edge-tts, PyAV and numpy (all in the brain's requirements). Behind an office HTTPS-inspecting proxy set
USE_SYSTEM_CERTS=true, as for the brain. Edge TTS is Microsoft's free read-aloud service: test audio only.
"""

import argparse
import asyncio
import os
import re
import sys
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from calls import CLIPS  # noqa: E402

RECORDINGS = HERE / "recordings"
RATE = 16000
LEAD_S = 0.6  # silence before and after each clip, as a person leaves when recording (prepare.py trims it)

# The caller is a man by default, so he never sounds like the agent's own voices. Roman-script Hinglish is read by the
# Indian-English voice (the Hindi voices read Latin script as English anyway).
VOICE_SETS = {
    "male": {"en": "en-IN-PrabhatNeural", "hi": "hi-IN-MadhurNeural", "hinglish": "en-IN-PrabhatNeural"},
    "female": {"en": "en-IN-NeerjaNeural", "hi": "hi-IN-SwaraNeural", "hinglish": "en-IN-NeerjaNeural"},
}
DEFAULT_PAUSE_S = 1.5
_PAUSE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:s\b|sec)", re.I)  # "about 1.5 seconds", "~1.5 s", "about 1 second"


def pause_seconds(note: str) -> float:
    """The pause a clip's note asks for at its "..." (1.5 s when the note gives no number)."""
    m = _PAUSE.search(note or "")
    return float(m.group(1)) if m else DEFAULT_PAUSE_S


def parts(text: str) -> list[str]:
    """The words to speak, split where the script pauses ("..."); a pause sits between each part."""
    return [p.strip(" ,") for p in text.split("...") if p.strip(" ,")]


def decode_mp3(data: bytes) -> np.ndarray:
    """Edge TTS mp3 -> int16 mono 16 kHz."""
    import io

    import av

    out = []
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    with av.open(io.BytesIO(data)) as f:
        for frame in f.decode(audio=0):
            out.extend(r.to_ndarray().reshape(-1) for r in resampler.resample(frame))
        out.extend(r.to_ndarray().reshape(-1) for r in resampler.resample(None))
    return np.concatenate(out).astype(np.int16) if out else np.zeros(0, np.int16)


def trim(x: np.ndarray, frame: int = 320) -> np.ndarray:
    """Cut the silence Edge TTS puts around each piece (~0.5 s), so a scripted pause is exactly as long as asked."""
    n = len(x) // frame
    if not n:
        return x
    rms = np.sqrt((x[: n * frame].astype(np.float64).reshape(n, frame) ** 2).mean(axis=1))
    voiced = np.flatnonzero(rms > max(rms.max() * 0.03, 30))  # within ~30 dB of the loudest frame
    if not len(voiced):
        return x
    return x[max(0, voiced[0] - 1) * frame: (voiced[-1] + 2) * frame]


async def speak(text: str, voice: str, rate: str, tries: int = 4) -> np.ndarray:
    """One piece of speech. Edge TTS sometimes drops a request: tried again a few times with a short wait."""
    import edge_tts

    for attempt in range(tries):
        try:
            audio = bytearray()
            async for chunk in edge_tts.Communicate(text, voice, rate=rate).stream():
                if chunk["type"] == "audio":
                    audio += chunk["data"]
            if not audio:
                raise RuntimeError(f"Edge TTS returned no audio for {text!r}")
            return trim(decode_mp3(bytes(audio)))
        except Exception:
            if attempt == tries - 1:
                raise
            await asyncio.sleep(1.5 * (attempt + 1))
    raise AssertionError("unreachable")


async def make_clip(name: str, voices: dict[str, str], rate: str) -> np.ndarray:
    lang, text, note = CLIPS[name]
    gap = np.zeros(int(pause_seconds(note) * RATE), np.int16)
    lead = np.zeros(int(LEAD_S * RATE), np.int16)
    pieces = [lead]
    for i, words in enumerate(parts(text)):
        if i:
            pieces.append(gap)
        pieces.append(await speak(words, voices[lang], rate))
    pieces.append(lead)
    return np.concatenate(pieces)


def write_wav(path: Path, x: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(x.astype(np.int16).tobytes())


def existing(name: str) -> Path | None:
    return next((p for p in RECORDINGS.glob(f"{name}.*") if p.is_file()), None)


async def main() -> None:
    ap = argparse.ArgumentParser(description="Make the voicetest caller clips with Edge TTS")
    ap.add_argument("--voices", choices=sorted(VOICE_SETS), default="male", help="the caller's voice (default: male)")
    ap.add_argument("--rate", default="+0%", help="speaking speed, e.g. -10%% (slower) or +10%%")
    ap.add_argument("--only", default="", help="comma-separated clip names (default: every clip)")
    ap.add_argument("--force", action="store_true", help="replace clips that are already there (your recordings too)")
    args = ap.parse_args()

    if os.environ.get("USE_SYSTEM_CERTS", "").lower() in ("1", "true", "yes"):
        import truststore

        truststore.inject_into_ssl()

    wanted = [n.strip() for n in args.only.split(",") if n.strip()] or list(CLIPS)
    unknown = [n for n in wanted if n not in CLIPS]
    if unknown:
        sys.exit(f"unknown clips: {', '.join(unknown)} (see CLIPS in calls.py)")
    voices = VOICE_SETS[args.voices]
    made, kept, failed = 0, 0, []
    for name in wanted:
        old = existing(name)
        if old and not args.force:
            kept += 1
            continue
        try:
            audio = await make_clip(name, voices, args.rate)
        except Exception as e:  # one bad clip doesn't stop the rest; run.py skips calls whose clips are missing
            failed.append(name)
            print(f"  {name:18} FAILED: {type(e).__name__}: {e}")
            continue
        if old and old.suffix.lower() != ".wav":
            old.unlink()  # one file per clip, or prepare.py could pick the old one
        write_wav(RECORDINGS / f"{name}.wav", audio)
        made += 1
        lang, text, _ = CLIPS[name]
        print(f"  {name:18} {len(audio) / RATE:5.1f} s  {voices[lang]:20} {text[:60]}")
    print(f"\n{made} made, {kept} already there (use --force to replace), {len(failed)} failed"
          f"{': ' + ', '.join(failed) if failed else ''}. Folder: {RECORDINGS}")
    print("Next: run the engine test; it prepares the clips from this folder (tests/voice/engine/README.md).")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
