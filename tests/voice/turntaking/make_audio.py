"""Make the bench's caller audio: real synthesised speech (Edge TTS, male Indian voices, so it never sounds like the
agent), 16 kHz mono WAV, plus generated noises. Run once with the brain's Python (it has edge-tts and PyAV):

    brain/.venv/Scripts/python tests/voice/turntaking/make_audio.py

Pauses inside a sentence are cut in at a word boundary of ONE synthesised sentence, so the intonation before the
pause is "still going" (as when a person hesitates), not the falling end of a finished sentence. That matters for
Smart Turn, which listens to intonation. Output: tests/voice/turntaking/audio/*.wav and manifest.json.
"""

import asyncio
import io
import json
import wave
from pathlib import Path

import av
import edge_tts
import numpy as np

OUT = Path(__file__).resolve().parent / "audio"
RATE = 16000
EN, HI = "en-IN-PrabhatNeural", "hi-IN-MadhurNeural"

COMPLETE = [  # (id, voice, text, words)
    ("q_en_minbal", EN, "What is the minimum balance for a savings account?"),
    ("q_en_fd", EN, "What is the FD interest rate for senior citizens for one year?"),
    ("q_en_block", EN, "How do I block my debit card?"),
    ("q_en_car", EN, "Tell me the interest rate on a car loan."),
    ("q_hi_minbal", HI, "सेविंग्स अकाउंट में मिनिमम बैलेंस कितना रखना होता है?"),
    ("q_hi_fd", HI, "सीनियर सिटीजन के लिए एफडी की ब्याज दर क्या है?"),
    ("q_hx_balance", EN, "Mera account balance kitna hai?"),
    ("q_hx_fd", EN, "FD ka interest rate kya hai senior citizens ke liye?"),
]
PAUSED = [  # (id, voice, text, pause after this word (1-based), the turn the caller meant)
    ("p_fd_rates", EN, "I want to know the FD rates for senior citizens.", 6, "no_connector"),
    ("p_tell_me", EN, "Can you tell me the minimum balance for the Royale account?", 4, "no_connector"),
    ("p_interest", EN, "What is the interest rate on a two year FD?", 5, "no_connector"),
    ("p_senior", EN, "Senior citizen FD rate for thirteen months please.", 4, "no_connector"),
    ("p_ends_with", EN, "My account number ends with four five one two.", 5, "connector"),
    ("p_lost_and", EN, "I lost my card yesterday and I want to block it.", 6, "connector"),
    ("p_mujhe_mein", EN, "Mujhe apne FD ke baare mein jaankari chahiye.", 6, "connector"),
    ("p_hi_aur", HI, "मुझे अपना बैलेंस देखना है और पिछले पाँच ट्रांज़ैक्शन भी।", 5, "connector"),
]
PAUSES_MS = (600, 900, 1200)
BACKCHANNEL = [("b_haan", HI, "हाँ"), ("b_hmm", EN, "Hmm."), ("b_okay", EN, "Okay."), ("b_achha", HI, "अच्छा"),
               ("b_ji", HI, "जी"), ("b_right", EN, "Right.")]
INTERRUPT = [("i_ruko", HI, "रुको"), ("i_wait", EN, "Wait."), ("i_stop", EN, "Stop."),
             ("i_nahi", EN, "Nahi nahi, mujhe FD ka rate chahiye."), ("i_sorry", EN, "Sorry, what about senior citizens?"),
             ("i_actually", EN, "Actually, I want to block my card.")]
BABBLE = ["The match last night was really good, did you watch it?", "Please pass the newspaper from the table.",
          "आज मौसम बहुत अच्छा है, बाहर चलते हैं।", "The prices of vegetables have gone up again this week."]


def decode(mp3: bytes) -> np.ndarray:
    with av.open(io.BytesIO(mp3)) as c:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        chunks = [f.to_ndarray().reshape(-1) for frame in c.decode(audio=0) for f in resampler.resample(frame)]
        chunks += [f.to_ndarray().reshape(-1) for f in resampler.resample(None)]
    return np.concatenate(chunks).astype(np.int16)


async def speak(voice: str, text: str) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Audio and each word's (start_s, end_s). Edge sometimes returns nothing for one word: retried, then padded."""
    for attempt in range(3):
        try:
            return await _speak(voice, text if attempt < 2 else text + ".")
        except edge_tts.exceptions.NoAudioReceived:
            await asyncio.sleep(1)
    raise RuntimeError(f"no audio for {text!r}")


async def _speak(voice: str, text: str) -> tuple[np.ndarray, list[tuple[float, float]]]:
    audio, words = bytearray(), []
    async for chunk in edge_tts.Communicate(text, voice, boundary="WordBoundary").stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
        elif chunk["type"] == "WordBoundary":
            start = chunk["offset"] / 1e7
            words.append((start, start + chunk["duration"] / 1e7))
    a = decode(bytes(audio))
    loud = np.nonzero(np.abs(a) > 300)[0]
    start = max(0, loud[0] - 800) if len(loud) else 0
    shift = start / RATE  # word times are from the untrimmed start
    return (a[start: loud[-1] + 1600] if len(loud) else a), [(s - shift, e - shift) for s, e in words]


def save(name: str, a: np.ndarray) -> None:
    with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(a.astype(np.int16).tobytes())


def noises(rng: np.random.Generator) -> dict[str, np.ndarray]:
    t = np.arange(int(RATE * 0.35)) / RATE
    cough = rng.normal(0, 1, len(t)) * np.exp(-t * 18) * 9000
    cough = np.convolve(cough, np.ones(6) / 6, mode="same")
    slam = np.concatenate([rng.normal(0, 1, 400) * 20000 * np.exp(-np.arange(400) / 60), np.zeros(4000)])
    clicks = np.zeros(RATE * 2)
    for i in range(14):
        p = int(i * RATE * 0.14 + rng.integers(0, 600))
        clicks[p:p + 160] += rng.normal(0, 1, 160) * 7000 * np.exp(-np.arange(160) / 25)
    white = rng.normal(0, 1, RATE * 3)
    pink = np.cumsum(white) * 0.02
    pink = (pink - np.convolve(pink, np.ones(400) / 400, mode="same")) * 1200
    return {"n_cough": cough, "n_slam": slam, "n_clicks": clicks, "n_pink": pink}


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"complete": [], "paused": [], "backchannel": [], "interrupt": [], "noise": [], "babble": None}
    for name, voice, text in COMPLETE:
        a, _ = await speak(voice, text)
        save(name, a)
        manifest["complete"].append({"id": name, "text": text, "ms": round(len(a) / RATE * 1000)})
    for name, voice, text, after, kind in PAUSED:
        a, words = await speak(voice, text)
        gap_end = words[after][0] if after < len(words) else words[after - 1][1]
        cut = int(((words[after - 1][1] + gap_end) / 2) * RATE)  # between the two words
        cut = max(RATE // 4, min(len(a) - RATE // 4, cut))
        parts = text.split()
        for ms in PAUSES_MS:
            clip = np.concatenate([a[:cut], np.zeros(int(RATE * ms / 1000), dtype=np.int16), a[cut:]])
            save(f"{name}_{ms}", clip)
            manifest["paused"].append({"id": f"{name}_{ms}", "text": text, "first": " ".join(parts[:after]),
                                       "rest": " ".join(parts[after:]), "pause_ms": ms, "kind": kind,
                                       "pause_at_ms": round(cut / RATE * 1000), "ms": round(len(clip) / RATE * 1000)})
    for group, items in (("backchannel", BACKCHANNEL), ("interrupt", INTERRUPT)):
        for name, voice, text in items:
            a, _ = await speak(voice, text)
            save(name, a)
            manifest[group].append({"id": name, "text": text, "ms": round(len(a) / RATE * 1000)})
    voices = [EN, "en-IN-NeerjaNeural", "hi-IN-SwaraNeural", HI]
    parts = [(await speak(v, t))[0].astype(np.float32) for v, t in zip(voices, BABBLE)]
    n = max(len(p) for p in parts)
    babble = sum(np.pad(p, (0, n - len(p))) for p in parts) / 2.0  # four people talking at once
    save("n_babble", np.clip(babble, -32768, 32767))
    manifest["noise"].append({"id": "n_babble", "text": "", "ms": round(n / RATE * 1000), "kind": "background speech"})
    for name, a in noises(np.random.default_rng(7)).items():
        save(name, np.clip(a, -32768, 32767))
        manifest["noise"].append({"id": name, "text": "", "ms": round(len(a) / RATE * 1000), "kind": name[2:]})
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print({k: len(v) for k, v in manifest.items() if isinstance(v, list)})


if __name__ == "__main__":
    asyncio.run(main())
