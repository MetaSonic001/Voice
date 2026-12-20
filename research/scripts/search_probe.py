"""S4: why does one query embedding take ~3.5 s on the office laptop? Free: no LLM, no Sarvam.

Runs the brain's own search model (and the PII model) alone, in a fresh container, and times them:
  A. back to back (is the model slow to compute?)
  B. after pauses of 2, 8 and 20 s (does its memory go cold between questions?)
  C. with 1, 2, 4 and 8 threads, and with ONNX Runtime's thread spinning off
Then prints a one-line verdict. Stop the running brain first (memory): see research/office-tests.md.

Run (repo root):
  docker compose stop brain
  Get-Content research\\scripts\\search_probe.py | docker compose run --rm --no-deps -T brain python -
  docker compose start brain
"""

import gc
import os
import statistics
import time

QUERIES = ["What is the minimum balance for a savings account?", "FD ka interest rate kya hai senior citizen ke liye",
           "annual fee on the credit card", "home loan ke liye kya documents chahiye", "recurring deposit interest rates",
           "gold loan ka interest rate kitna hai", "debit card charges on savings account", "health insurance plans"]


from pathlib import Path

MODELS = Path("/app/models") if Path("/app/models").is_dir() else Path("brain/models")  # the brain container, or the repo


def ms(t: float) -> int:
    return round((time.perf_counter() - t) * 1000)


def timed(fn, text: str) -> int:
    t = time.perf_counter()
    fn(text)
    return ms(t)


def env() -> None:
    flags = ""
    try:
        cpu = open("/proc/cpuinfo").read()
        flags = " ".join(f for f in ("avx2", "avx512f", "avx512_vnni", "avx_vnni", "fma") if f" {f}" in cpu)
        mem = {l.split(":")[0]: l.split()[1] for l in open("/proc/meminfo") if l.split(":")[0] in ("MemTotal", "MemAvailable")}
    except OSError:
        mem = {}
    import onnxruntime as ort
    print(f"cpus={os.cpu_count()} flags=[{flags}] mem_total_mb={int(mem.get('MemTotal', 0)) // 1024} "
          f"mem_available_mb={int(mem.get('MemAvailable', 0)) // 1024} onnxruntime={ort.__version__}")


def onnx_embedder(s, threads: int, spin: bool = True):
    """The brain's OnnxEmbedder, built the same way; spin=False turns ONNX Runtime's busy-waiting threads off."""
    import onnxruntime as ort
    from transformers import AutoTokenizer

    from app.adapters.models import OnnxEmbedder

    if spin:
        return OnnxEmbedder(s.embed_model, s.embed_dim, models_dir=MODELS, threads=threads)
    e = OnnxEmbedder.__new__(OnnxEmbedder)
    folder = MODELS / f"{s.embed_model.split('/')[-1]}-onnx"
    o = ort.SessionOptions()
    o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    o.intra_op_num_threads = threads
    o.add_session_config_entry("session.intra_op.allow_spinning", "0")
    import threading
    e.device, e.name, e.dim, e.max_len, e._lock = "cpu (onnx)", s.embed_model, s.embed_dim, 512, threading.Lock()
    tok_dir = folder / "onnx" if (folder / "onnx" / "tokenizer.json").exists() else folder
    e._tok = AutoTokenizer.from_pretrained(str(tok_dir))
    e._session = ort.InferenceSession(str(folder / "onnx" / "model.onnx"), o, providers=["CPUExecutionProvider"])
    return e


def run_embedder(label: str, e) -> dict:
    timed(e.embed_query, "warm up")
    back = [timed(e.embed_query, q) for q in QUERIES]
    paused = {}
    for pause in (2, 8, 20):
        times = []
        for q in QUERIES[:2]:
            time.sleep(pause)
            times.append(timed(e.embed_query, q))
        paused[pause] = times
    row = {"back_to_back_median": statistics.median(back), "back_to_back_max": max(back),
           **{f"after_{p}s": v for p, v in paused.items()}}
    print(f"  {label:<22} {row}")
    return row


def main() -> None:
    from app.config import get_settings

    s = get_settings()
    env()
    print(f"embedder: {s.embed_model}, runtime={s.search_runtime}, SEARCH_THREADS={s.search_threads}")
    if s.search_runtime != "onnx":
        print("  note: this brain uses PyTorch for search (SEARCH_RUNTIME=torch); the probe times the ONNX files if present")
    rows = {}
    for threads, spin in ((4, True), (4, False), (2, True), (1, True), (8, True)):
        label = f"threads={threads}" + ("" if spin else " no-spin")
        t = time.perf_counter()
        try:
            e = onnx_embedder(s, threads, spin)
        except Exception as exc:  # noqa: BLE001 - a missing model file is reported, the rest still runs
            print(f"  {label:<22} could not load: {type(exc).__name__}: {exc}")
            break
        print(f"  {label:<22} load {ms(t)} ms")
        rows[label] = run_embedder(label, e)
        del e
        gc.collect()

    if getattr(s, "pii_guard", False):
        print("PII model:")
        try:
            from app.adapters.pii_model import PIIModelMasker

            t = time.perf_counter()
            m = PIIModelMasker(s)
            print(f"  load {ms(t)} ms")
            back = [timed(m.mask, q) for q in QUERIES]
            time.sleep(8)
            cold = timed(m.mask, QUERIES[0])
            print(f"  back_to_back_median={statistics.median(back)} max={max(back)} after_8s={cold}")
        except Exception as exc:  # noqa: BLE001
            print(f"  could not load: {type(exc).__name__}: {exc}")
    else:
        print("PII model: PII_GUARD is off in this brain")

    base = rows.get("threads=4")
    if base:
        warm, cold = base["back_to_back_median"], max(base["after_8s"] + base["after_20s"])
        if warm < 400 and cold > 3 * warm and cold > 800:
            verdict = "FAST when warm, SLOW after a pause: the model's memory goes cold (Windows/Docker memory), not compute"
        elif warm >= 1000:
            verdict = "SLOW even back to back: compute itself (threads / CPU / model file); compare the thread rows"
        else:
            verdict = "FAST in isolation: in the brain something else competes for the CPU during a turn"
        print(f"VERDICT: {verdict}")


if __name__ == "__main__":
    main()
