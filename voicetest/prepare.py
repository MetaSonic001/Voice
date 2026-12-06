"""Turn the owner's recordings into the test clips: 16 kHz mono WAV, silence trimmed at both ends, same loudness.

    python voicetest/prepare.py            reads voicetest/recordings/, writes voicetest/audio/ and audio/manifest.json

Put one file per clip in voicetest/recordings/, named as in calls.py (en_min_balance.wav, .m4a, .mp3, .ogg, .webm...).
Optional: noise_tv.*, noise_office.* (about 30 s of background, nobody speaking into the microphone).
Needs numpy and PyAV (both in the Pipecat venv and image).
"""

import json
import sys
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from calls import CALLS, CLIPS, NOISE_RECORDINGS, clips_used  # noqa: E402

HERE = Path(__file__).resolve().parent
RECORDINGS, AUDIO = HERE / "recordings", HERE / "audio"
RATE, FRAME = 16000, 320  # 20 ms
SPEECH_DBFS = -20.0  # every clip is brought to this speech loudness, so SNR means the same everywhere
EXTS = (".wav", ".m4a", ".mp3", ".ogg", ".webm", ".flac", ".aac", ".opus", ".mp4")


def decode(path: Path) -> np.ndarray:
    """Any audio file -> int16 mono 16 kHz (PyAV / FFmpeg)."""
    import av

    out = []
    resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
    with av.open(str(path)) as f:
        for frame in f.decode(audio=0):
            for r in resampler.resample(frame):
                out.append(r.to_ndarray().reshape(-1))
        for r in resampler.resample(None):
            out.append(r.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.int16) if out else np.zeros(0, np.int16)


def frame_db(x: np.ndarray) -> np.ndarray:
    n = len(x) // FRAME
    f = x[: n * FRAME].astype(np.float64).reshape(n, FRAME) / 32768
    return 20 * np.log10(np.sqrt((f ** 2).mean(axis=1)) + 1e-9)


def trim_and_level(x: np.ndarray) -> tuple[np.ndarray, dict]:
    db = frame_db(x)
    if not len(db):
        raise ValueError("empty recording")
    loud = np.percentile(db, 95)
    speech = db > max(loud - 30, -55)  # frames within 30 dB of the loud part count as speech
    idx = np.flatnonzero(speech)
    if not len(idx):
        raise ValueError("no speech found")
    start, end = max(0, idx[0] - 2), min(len(db), idx[-1] + 3)  # keep 40-60 ms around the speech
    y = x[start * FRAME: end * FRAME].astype(np.float64)
    sp = speech[start:end]
    rms = np.sqrt((y.reshape(-1, FRAME)[sp] ** 2).mean()) / 32768
    gain = 10 ** (SPEECH_DBFS / 20) / max(rms, 1e-6)
    y = np.clip(y * gain, -32767, 32767).astype(np.int16)
    # the longest silence inside the clip (for the "pause" clips: is the pause really there?)
    inner, run, longest = sp[1:-1], 0, 0
    for s in inner:
        run = 0 if s else run + 1
        longest = max(longest, run)
    return y, {"seconds": round(len(y) / RATE, 2), "longest_pause_ms": longest * 20, "gain_db": round(20 * np.log10(gain), 1)}


def level_noise(x: np.ndarray) -> np.ndarray:
    rms = np.sqrt((x.astype(np.float64) ** 2).mean()) / 32768
    return np.clip(x * (10 ** (SPEECH_DBFS / 20) / max(rms, 1e-6)), -32767, 32767).astype(np.int16)


def pink(seconds: float, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    spec = np.fft.rfft(rng.standard_normal(n))
    spec /= np.sqrt(np.maximum(np.arange(len(spec)), 1))
    return level_noise((np.fft.irfft(spec, n) * 1000).astype(np.int16))


def babble(clips: dict[str, np.ndarray], seconds: float = 30) -> np.ndarray:
    """Four overlapping streams of the owner's own clips (a stand-in for people talking nearby)."""
    names = sorted(n for n in clips if not n.startswith("bc_"))
    n = int(seconds * RATE)
    out = np.zeros(n, np.float64)
    for k in range(4):
        pos = k * RATE // 3
        i = k * 3
        while pos < n:
            c = clips[names[i % len(names)]].astype(np.float64)
            out[pos: pos + len(c)] += c[: n - pos]
            pos += len(c) + RATE // 4
            i += 1
    return level_noise((out / max(np.abs(out).max(), 1.0) * 20000).astype(np.int16))


def write_wav(path: Path, x: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(x.astype(np.int16).tobytes())


def find(name: str) -> Path | None:
    for ext in EXTS:
        p = RECORDINGS / f"{name}{ext}"
        if p.exists():
            return p
    return None


def main() -> None:
    if not RECORDINGS.exists():
        sys.exit(f"put the recordings in {RECORDINGS}")
    manifest: dict = {"clips": {}, "noise": {}, "missing": []}
    clips: dict[str, np.ndarray] = {}
    for name in sorted(CLIPS):
        src = find(name)
        if not src:
            manifest["missing"].append(name)
            continue
        try:
            y, info = trim_and_level(decode(src))
        except ValueError as e:
            print(f"  {name}: {e}")
            manifest["missing"].append(name)
            continue
        clips[name] = y
        write_wav(AUDIO / "clips" / f"{name}.wav", y)
        manifest["clips"][name] = {**info, "source": src.name}
        note = ""
        if "pause" in name and info["longest_pause_ms"] < 600:
            note = "  <- the pause is short (under 0.6 s): re-record with a longer stop?"
        print(f"  {name:18} {info['seconds']:5.2f} s  longest pause {info['longest_pause_ms']:4d} ms{note}")

    for name in NOISE_RECORDINGS:
        src = find(name)
        if src:
            x = decode(src)
            manifest["noise"][name] = {"source": src.name, "seconds": round(len(x) / RATE, 1)}
            write_wav(AUDIO / "noise" / f"{name}.wav", level_noise(x))
        elif clips:  # stand-ins: babble from the owner's clips for people talking, pink noise for the TV
            stand_in = babble(clips) if name == "noise_office" else pink(30)
            manifest["noise"][name] = {"source": "generated: " + ("babble from your clips" if name == "noise_office" else "pink noise"),
                                       "seconds": 30.0}
            write_wav(AUDIO / "noise" / f"{name}.wav", stand_in)
        print(f"  {name:18} {manifest['noise'].get(name, {}).get('source', 'missing')}")

    needed = clips_used()
    missing = sorted(needed & set(manifest["missing"]))
    runnable = [c["id"] for c in CALLS if all(s.get("say", "") in clips or "say" not in s for s in c["steps"])
                and all(s["cut"]["clip"] in clips for s in c["steps"] if "cut" in s)]
    manifest["runnable_calls"] = runnable
    AUDIO.mkdir(parents=True, exist_ok=True)
    (AUDIO / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\n{len(clips)} clips ready; missing: {', '.join(missing) or 'none'}")
    print(f"calls that can run: {len(runnable)}/{len(CALLS)}  ({', '.join(runnable)})")


if __name__ == "__main__":
    main()
