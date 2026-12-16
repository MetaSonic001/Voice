"""Run a noise filter over the bench's noisy scenarios (groups E, F, G) and save the cleaned audio, so BOTH engines
can be benched with the filter in front of their VAD (`run_bench.py ... --filter offline:hush`).

Offline is a fair stand-in for real time here: Hush and RNNoise are causal (no lookahead), so each output sample
depends only on audio before it, exactly as in a live call.

    hush:    a Python 3.11 env with torch (CPU), deepfilterlib 0.5.6 and Hush's model code + checkpoint
             python filter_offline.py hush --hush-src <dir with model/> --ckpt <model_best.ckpt>
    rnnoise: brain/.venv/Scripts/python filter_offline.py rnnoise      (Pipecat's own RNNoiseFilter)

Also writes quality numbers: SI-SDR of the caller's speech before and after (higher = cleaner; needs the clean
reference, which we have because the bench mixes the noise in itself), and how much a noise-only clip is reduced.
"""

import argparse
import asyncio
import json
import sys
import wave
from copy import deepcopy
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from scenarios import RATE, build, render  # noqa: E402


def si_sdr(est: np.ndarray, ref: np.ndarray) -> float:
    """Scale-invariant SDR after lining the output up with the reference (a filter may delay audio a few ms)."""
    est, ref = est.astype(np.float64), ref.astype(np.float64)
    n = min(len(est), len(ref))
    best, lag = -1.0, 0
    for k in range(0, 801, 16):  # up to 50 ms of delay
        c = abs(est[k:n] @ ref[: n - k]) / (np.linalg.norm(est[k:n]) * np.linalg.norm(ref[: n - k]) + 1e-9)
        if c > best:
            best, lag = c, k
    est, ref = est[lag:n], ref[: n - lag]
    n = min(len(est), len(ref))
    est, ref = est[:n].astype(np.float64), ref[:n].astype(np.float64)
    ref = ref - ref.mean()
    est = est - est.mean()
    target = (est @ ref) / (ref @ ref + 1e-9) * ref
    return float(10 * np.log10((target @ target) / (((est - target) @ (est - target)) + 1e-9)))


def db(x: np.ndarray) -> float:
    return float(10 * np.log10(np.mean(x.astype(np.float64) ** 2) + 1e-9))


def hush_filter(src: str, ckpt: str):
    sys.path.insert(0, src)
    import torch
    from libdf import DF, erb, erb_norm, unit_norm
    from model.dfnet_se import DfNetSE, as_complex, as_real, get_config, get_norm_alpha

    config = get_config()
    model = DfNetSE(config)
    model.model.load_state_dict(torch.load(ckpt, map_location="cpu", weights_only=True))  # weights only: no code runs
    model.eval()
    alpha = get_norm_alpha(16000, 160, config.norm_tau)

    def run(pcm: np.ndarray) -> np.ndarray:
        wav = torch.tensor(pcm.astype(np.float32) / 32768.0).unsqueeze(0)
        df = DF(sr=16000, fft_size=320, hop_size=160, nb_bands=32, min_nb_erb_freqs=2)
        padded = torch.nn.functional.pad(wav, (0, 320))
        spec = df.analysis(padded.numpy(), reset=True)
        erb_feat = torch.as_tensor(erb_norm(erb(spec, df.erb_widths()), alpha)).unsqueeze(1)
        spec_feat = as_real(torch.as_tensor(unit_norm(spec[..., :64], alpha))).unsqueeze(1)
        spec_t = as_real(torch.as_tensor(spec)).unsqueeze(1)
        with torch.no_grad():
            enh = as_complex(model.model(spec_t.clone(), erb_feat, spec_feat)[0].squeeze(1))
        out = np.asarray(df.synthesis(enh.numpy(), reset=True), dtype=np.float32)[0]
        out = out[160: len(pcm) + 160]  # the model card's delay compensation (fft - hop)
        return np.clip(out * 32768.0, -32768, 32767).astype(np.int16)

    return run


def rnnoise_filter():
    sys.path.insert(0, str(HERE.parent))  # the bench (archived: the noise-filter decision is made, 13 Dec)
    from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

    def run(pcm: np.ndarray) -> np.ndarray:
        async def go():
            f = RNNoiseFilter()
            await f.start(RATE)
            out = bytearray()
            data = pcm.tobytes()
            for i in range(0, len(data), 640):  # 20 ms, as the transport delivers it
                out += await f.filter(data[i:i + 640])
            await f.stop()
            return np.frombuffer(bytes(out), dtype=np.int16)

        out = asyncio.run(go())
        return np.pad(out, (0, max(0, len(pcm) - len(out))))[: len(pcm)]

    return run


def save(path: Path, a: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(a.astype(np.int16).tobytes())


def main():
    p = argparse.ArgumentParser()
    p.add_argument("name", choices=["hush", "rnnoise"])
    p.add_argument("--hush-src", default="")
    p.add_argument("--ckpt", default="")
    a = p.parse_args()
    run = hush_filter(a.hush_src, a.ckpt) if a.name == "hush" else rnnoise_filter()
    out_dir = HERE / "audio_filtered" / a.name
    out_dir.mkdir(parents=True, exist_ok=True)
    quality = []
    for s in build():
        if s.group not in "EFG":
            continue
        pcm, _, marks = render(s)
        clean = run(pcm)
        save(out_dir / f"{s.id}.wav", clean)
        row = {"id": s.id, "group": s.group}
        if s.group == "G":  # the caller's speech with noise under it: how much cleaner is it?
            ref_s = deepcopy(s)
            for step in ref_s.steps:
                if step.mix:
                    step.mix = ""
            ref, _, _ = render(ref_s)
            n = min(len(ref), len(pcm))
            row.update(si_sdr_before=round(si_sdr(pcm[:n], ref[:n]), 1), si_sdr_after=round(si_sdr(clean[:n], ref[:n]), 1),
                       tail_db_before=round(db(pcm[int(marks["say_ends"][-1] * RATE):]), 1),
                       tail_db_after=round(db(clean[int(marks["say_ends"][-1] * RATE):]), 1))
        elif s.group == "F":  # a noise alone: how much of it is left?
            a0, a1 = int(marks["say_starts"][0] * RATE), int(marks["say_ends"][0] * RATE)
            row.update(noise_db_before=round(db(pcm[a0:a1]), 1), noise_db_after=round(db(clean[a0:a1]), 1))
        quality.append(row)
        print(json.dumps(row), flush=True)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / f"filter_quality_{a.name}.json").write_text(json.dumps(quality, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
