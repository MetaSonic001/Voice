"""Load and capacity: many callers at once on the brain's real turn path (ADR 0039).

    python -m tests run load --set steps=1,2,5,10 --set seconds=30 --set llm_ms=1100

What is real: the brain's code, the search models (bge-m3 on this machine's CPU or GPU), Postgres and the event loop.
What is not: the LLM is a stand-in that answers by rules after `llm_ms` (Bedrock's typical time, per call), so the
run costs nothing and measures only our side. Speech (Sarvam) is outside: it runs on Sarvam's servers.

Per step, N callers ask golden questions back to back for `seconds`. Measured: turn latency P50/P95/P99, errors,
turns per second, this process's CPU, memory, and event-loop lag (how late a 50 ms timer fires: when it grows, the
brain is too busy to keep audio and turns on time). From the CPU used per turn it estimates how many calls one vCPU
can carry (a caller speaks about once every 12 s). An estimate from a laptop: confirm on the UAT node.
"""

from __future__ import annotations

import asyncio
import os
import random
import statistics
import time

from tests.kit import cli

TURN_EVERY_S = 12.0  # a caller's turn comes about every 12 s in the recorded calls (speak, listen, speak)
HEADROOM = 0.7  # plan to use at most 70% of a CPU


class SlowLLM:
    """The test's rule-based LLM, after a fixed wait: a stand-in for Bedrock's time without its cost."""

    def __init__(self, inner, delay_ms: int):
        self.inner, self.delay = inner, delay_ms / 1000

    async def json(self, *args, **kwargs):
        await asyncio.sleep(self.delay * 0.6)  # understanding: the shorter call
        return await self.inner.json(*args, **kwargs)

    async def stream(self, model, messages, meta, max_tokens=None, effort=None):
        await asyncio.sleep(self.delay * 0.4)  # answer: first token
        async for delta in self.inner.stream(model, messages, meta, max_tokens=max_tokens, effort=effort):
            yield delta

    async def close(self):
        pass


def pct(values: list[float], q: float) -> float | None:
    values = sorted(values)
    return round(values[min(len(values) - 1, int(q * len(values)))]) if values else None


async def step(c, questions: list[str], callers: int, seconds: int) -> dict:
    import psutil

    proc = psutil.Process()
    latencies, errors, sessions, lags = [], 0, [], []
    stop_at = time.perf_counter() + seconds

    async def caller(n: int):
        nonlocal errors
        sid = str(c.traces.create_session(caller_number=None)["id"])
        sessions.append(sid)
        rnd = random.Random(n)
        while time.perf_counter() < stop_at:
            t = time.perf_counter()
            try:
                reply = await c.conversation.ask(rnd.choice(questions), sid)
                if reply.outcome == "error":
                    errors += 1
            except Exception:
                errors += 1
            latencies.append((time.perf_counter() - t) * 1000)

    async def ticker():
        while time.perf_counter() < stop_at:
            t = time.perf_counter()
            await asyncio.sleep(0.05)
            lags.append((time.perf_counter() - t - 0.05) * 1000)

    cpu0, wall0 = proc.cpu_times(), time.perf_counter()
    proc.cpu_percent(None)
    await asyncio.gather(ticker(), *(caller(n) for n in range(callers)))
    wall = time.perf_counter() - wall0
    cpu1 = proc.cpu_times()
    cpu_s = (cpu1.user - cpu0.user) + (cpu1.system - cpu0.system)
    turns = len(latencies)
    return {"callers": callers, "turns": turns, "errors": errors, "turns_per_s": round(turns / wall, 2),
            "p50_ms": pct(latencies, 0.5), "p95_ms": pct(latencies, 0.95), "p99_ms": pct(latencies, 0.99),
            "loop_lag_p95_ms": pct(lags, 0.95), "loop_lag_max_ms": round(max(lags)) if lags else None,
            "cpu_percent": round(100 * cpu_s / wall, 1), "cpu_ms_per_turn": round(1000 * cpu_s / turns) if turns else None,
            "rss_mb": round(proc.memory_info().rss / 2**20), "_sessions": sessions}


async def main() -> None:
    run, params = cli.start("load")
    from app.config import Settings
    from app.container import build
    from app.services import maintenance
    from app.services.evals import load_golden
    from tests.kit.fakes import FakeLLM

    steps = sorted({max(1, min(200, int(x))) for x in str(params.get("steps") or "1").split(",") if x.strip().isdigit()})
    seconds, llm_ms = int(params.get("seconds") or 30), int(params.get("llm_ms") or 0)
    run.progress(done=0, total=len(steps), current="loading the brain (search models, database)")
    s = Settings(judge_mode="off", record_calls=False, export_calls=False)
    c = build(s, start_worker=False, overrides={"llm": SlowLLM(FakeLLM(), llm_ms)})
    questions = [i["q"] for i in load_golden(s.test_packs_dir / "golden.yaml") if not i.get("history")]
    await c.conversation.ask(questions[0], None)  # warm the models once, outside the measurement
    results = []
    for n, callers in enumerate(steps):
        if run.cancelled():
            break
        run.progress(done=n, current=f"{callers} callers at once for {seconds} s")
        r = await step(c, questions, callers, seconds)
        for sid in r.pop("_sessions"):
            await asyncio.to_thread(maintenance.delete_call, c.db, c.recordings.files, sid, None)
        results.append(r)
        bad = r["errors"] > 0 or (r["loop_lag_p95_ms"] or 0) > 100
        run.item(f"{callers:03d}-callers", "failed" if bad else "passed", name=f"{callers} callers at once",
                 group="steps", duration_ms=seconds * 1000,
                 message=f"{r['errors']} errors" if r["errors"] else f"event loop {r['loop_lag_p95_ms']} ms late" if bad else "",
                 **r)
        print(f"{callers:4} callers  {r['turns']:5} turns  p50 {r['p50_ms']} ms  p95 {r['p95_ms']} ms  "
              f"cpu {r['cpu_percent']}%  lag p95 {r['loop_lag_p95_ms']} ms  errors {r['errors']}", flush=True)
    per_turn = [r["cpu_ms_per_turn"] for r in results if r["cpu_ms_per_turn"]]
    cpu_turn = statistics.median(per_turn) if per_turn else None
    calls_per_vcpu = round(HEADROOM * TURN_EVERY_S * 1000 / cpu_turn, 1) if cpu_turn else None
    base = results[0]["p50_ms"] if results else None
    knee = next((r["callers"] for r in results if base and r["p95_ms"] and r["p95_ms"] > 2 * base), None)
    run.data["metrics"] = {"steps": results, "llm_stand_in_ms": llm_ms, "cpu_ms_per_turn": cpu_turn,
                           "calls_per_vcpu_estimate": calls_per_vcpu, "latency_knee_callers": knee,
                           "machine_cpus": os.cpu_count(), "reranker": c.retriever.reranker.name,
                           "assumption": f"one turn every {TURN_EVERY_S:.0f} s per call, at most {HEADROOM:.0%} CPU"}
    run.data["cost"] = {"mode": "free", "live_llm_calls": 0}
    if results:
        worst = max(r["errors"] for r in results)
        run.gate("Errors under load", worst, "= 0", worst == 0)
        lag = max(r["loop_lag_p95_ms"] or 0 for r in results)
        run.gate("Event-loop lag P95 (worst step)", lag, "<= 100 ms", lag <= 100,
                 "above this, audio and turns start to slip")
    try:
        await c.close()
    except RuntimeError:
        pass
    run.finish("cancelled" if run.cancelled() else None)


if __name__ == "__main__":
    asyncio.run(main())
