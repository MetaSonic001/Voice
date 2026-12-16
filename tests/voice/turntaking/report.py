"""Summarise bench results (bench/results/bench_*.json) into one Markdown table per scenario group.

    python tests/voice/turntaking/report.py > tests/voice/turntaking/results/summary.md
"""

import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))] if xs else None


def ms(x):
    return "-" if x is None else f"{round(x * 1000)} ms"


def load(files):
    """The newest run wins for each (engine, group): a re-run replaces older results of the same groups."""
    latest: dict[tuple[str, str], tuple[float, list]] = {}
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        engine = d["engine"].removesuffix("_none") if d["engine"].startswith("builtin") else d["engine"]
        for g in sorted({r["group"] for r in d["results"]}):
            if (engine, g) not in latest or f.stat().st_mtime > latest[(engine, g)][0]:
                latest[(engine, g)] = (f.stat().st_mtime, [r for r in d["results"] if r["group"] == g])
    runs: dict[str, list] = {}
    for (engine, _), (_, results) in sorted(latest.items()):
        runs.setdefault(engine, []).extend(results)
    return runs


def main():
    files = sorted((HERE / "results").glob("bench_*.json"))
    if len(sys.argv) > 1:
        files = [f for f in files if any(a in f.name for a in sys.argv[1:])]
    runs = load(files)
    groups = {"A": "A. Complete question: end of turn", "B": "B. Pause inside a question (should stay one turn)",
              "C": "C. Backchannel while the agent talks (should NOT stop it)",
              "D": "D. Real interruption (should stop it fast)", "E": "E. Noise while the agent talks (should NOT stop it)",
              "F": "F. Noise while listening (should NOT start a turn)", "G": "G. Question with noise under it (10 / 5 dB)"}
    for g, title in groups.items():
        rows = []
        for engine, results in runs.items():
            r = [x for x in results if x["group"] == g]
            if not r:
                continue
            ok = sum(x["ok"] for x in r)
            line = {"engine": engine, "ok": f"{ok}/{len(r)}"}
            if g in "ABG":
                eps = [x["endpoint_s"] for x in r if x.get("endpoint_s") is not None and x["ok"]]
                line.update(p50=ms(pct(eps, 0.5)), p90=ms(pct(eps, 0.9)), mean=ms(statistics.mean(eps) if eps else None))
            if g == "B":
                for kind in ("connector", "no_connector"):
                    sub = [x for x in r if x["note"].startswith(kind)]
                    line[kind] = f"{sum(x['ok'] for x in sub)}/{len(sub)}"
                for pause in (600, 900, 1200):
                    sub = [x for x in r if f"pause {pause}" in x["note"]]
                    line[f"{pause} ms"] = f"{sum(x['ok'] for x in sub)}/{len(sub)}"
            if g in "CDE":
                line["stopped"] = sum(bool(x.get("stopped")) for x in r)
                line["ducked"] = sum(bool(x.get("ducked")) for x in r)
                stops = [x["stop_after_s"] for x in r if x.get("stop_after_s")]
                if g == "D":
                    line.update(stop_p50=ms(pct(stops, 0.5)), stop_max=ms(max(stops) if stops else None),
                                answered=sum(bool(x.get("answered_new")) for x in r if "answered_new" in x))
            if g == "F":
                line["false_turns"] = sum(bool(x["questions"]) for x in r)
            rows.append(line)
        if not rows:
            continue
        print(f"\n### {title}\n")
        keys = list(dict.fromkeys(k for row in rows for k in row))
        print("| " + " | ".join(keys) + " |")
        print("|" + "---|" * len(keys))
        for row in rows:
            print("| " + " | ".join(str(row.get(k, "")) for k in keys) + " |")
        fails = {e: [x["id"] for x in res if x["group"] == g and not x["ok"]] for e, res in runs.items()}
        fails = {e: f for e, f in fails.items() if f}
        if fails:
            print("\nNot as expected: " + "; ".join(f"**{e}**: {', '.join(f)}" for e, f in fails.items()))


if __name__ == "__main__":
    main()
