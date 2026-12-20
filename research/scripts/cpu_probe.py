"""S5: do the search model and the PII model slow each other down when they run at the same moment? Free: no LLM.

In a Vaani turn the PII check and the early search start together (office A2, 21 Dec: PII 1.4 s and search past 3 s on
the same turns, while S4 found both fast alone). This times, in a fresh container, with the brain's own model classes:
  A. each model alone
  B. both at the same moment (what a turn does)
  C. B again with fewer search threads (does sharing the cores fairly help?)
and prints a verdict and the thread settings to use. Stop the running brain first (memory).

Run (repo root, the Vaani folder):
  docker compose stop brain
  Get-Content research\\scripts\\cpu_probe.py | docker compose run --rm --no-deps -T brain python -
  docker compose start brain
"""

import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

QUERIES = ["What is the minimum balance for a savings account?", "FD ka interest rate kya hai senior citizen ke liye",
           "annual fee on the credit card", "home loan ke liye kya documents chahiye", "recurring deposit interest rates",
           "gold loan ka interest rate kitna hai", "debit card charges on savings account", "health insurance plans"]
MODELS = Path("/app/models") if Path("/app/models").is_dir() else Path("brain/models")


def ms(t: float) -> int:
    return round((time.perf_counter() - t) * 1000)


def timed(fn, text: str) -> int:
    t = time.perf_counter()
    fn(text)
    return ms(t)


def together(embed, mask, text: str) -> tuple[int, int]:
    """Both models on the same words at the same moment, each in its own thread (as asyncio.to_thread does)."""
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(timed, embed, text), pool.submit(timed, mask, text)
        return a.result(), b.result()


def row(label: str, embed, mask) -> dict:
    alone_e = [timed(embed, q + " ?") for q in QUERIES]
    alone_p = [timed(mask, q + " ?") for q in QUERIES]
    both = [together(embed, mask, q + " !") for q in QUERIES]
    r = {"embed_alone": statistics.median(alone_e), "pii_alone": statistics.median(alone_p),
         "embed_together": statistics.median(x for x, _ in both), "pii_together": statistics.median(y for _, y in both),
         "worst_together": max(max(x, y) for x, y in both)}
    print(f"  {label:<26} {r}")
    return r


def main() -> None:
    from app.adapters.models import OnnxEmbedder
    from app.adapters.pii_model import PIIModelMasker
    from app.config import get_settings

    s = get_settings()
    print(f"cpus={os.cpu_count()} SEARCH_RUNTIME={s.search_runtime} SEARCH_THREADS={s.search_threads} "
          f"PII_THREADS={s.pii_threads} PII_GUARD={s.pii_guard}")
    try:
        mask = PIIModelMasker(s).mask
    except Exception as exc:  # noqa: BLE001 - no PII model here: the search rows still run, "pii" is then a no-op
        print(f"PII model not loaded ({exc}); PII columns are meaningless in this run")
        mask = str.strip
    mask("warm up")
    rows = {}
    for threads in sorted({s.search_threads, 4, 2}, reverse=True):
        if s.search_runtime == "onnx":  # the brain's own runtime, as container.py builds it
            e = OnnxEmbedder(s.embed_model, s.embed_dim, models_dir=MODELS, threads=threads)
        else:
            import torch

            from app.adapters.models import TransformerEmbedder

            torch.set_num_threads(threads)
            e = TransformerEmbedder(s.embed_model, s.embed_dim, s.device, models_dir=MODELS)
        e.embed_query("warm up")
        rows[threads] = row(f"search threads={threads}", e.embed_query, mask)
        del e
    base = rows[s.search_threads]
    slowdown = base["worst_together"] / max(base["embed_alone"], base["pii_alone"], 1)
    best = min(rows, key=lambda t: rows[t]["worst_together"])
    if slowdown < 1.5:
        verdict = "no real contention between the two models: the slow turns came from elsewhere (laptop power saving)"
    else:
        verdict = (f"contention: together is {slowdown:.1f}x slower than alone. Best: SEARCH_THREADS={best} "
                   f"(worst together {rows[best]['worst_together']} ms)")
    print(f"VERDICT: {verdict}")


if __name__ == "__main__":
    main()
