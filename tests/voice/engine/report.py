"""Compare the voice set-ups from one or more runs of run.py.

    python tests/voice/engine/report.py <tag> [<tag> ...]       prints Markdown, writes <results>/<first tag>/report.md and
                                                       summary.json (what the UI's /voicetest page shows)

Every number is from the caller's side (run.py's clock), measured the same way for both engines, except the rows
marked "engine's own" and "brain", which come from each engine's events and from the brain's call record.
"""

import json
import os
import re
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from calls import CLIPS  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = Path(os.environ.get("VOICETEST_RESULTS") or HERE.parents[2] / "brain" / "data" / "voicetest")
LABELS = {"builtin": "Built-in: Silero + our rules", "pipecat_smart": "Pipecat: Silero + Smart Turn v3",
          "pipecat_sarvam": "Pipecat: Sarvam VAD + our rules",
          "pipecat_pure": "Pipecat: Silero + Smart Turn v3, no rules of ours",
          "pipecat_smart_ai": "Pipecat: Smart Turn v3 + the brain says when finished",
          "pipecat_smart_short": "Pipecat: Smart Turn v3, 1.2 s fallback",
          "pipecat_smart_phone": "Pipecat: chosen set-up, over a phone line (8 kHz G.711)",
          "pipecat_smart_ai_phone": "Pipecat: chosen set-up, over a phone line (8 kHz G.711)"}


def label(run: dict) -> str:
    if run.get("variant"):
        return LABELS.get(run["variant"], run["variant"])
    if run["engine"] != "pipecat":  # runs from before the three variants
        return "built-in"
    m = run.get("pipecat_modes") or {}
    parts = [m.get("turn_mode"), m.get("barge_in"), m.get("stt") or m.get("stt_provider")]
    return "pipecat (" + ", ".join(p for p in parts if p) + ")" if any(parts) else "pipecat"


def pct(xs: list[float], q: float):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return xs[min(len(xs) - 1, max(0, int(-(-q * len(xs) // 1)) - 1))]  # nearest rank


def ms(x) -> str:
    return "-" if x is None else f"{round(x)} ms"


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def frac(ok: int, n: int) -> str:
    return f"{ok}/{n}" if n else "-"


def wer(ref: str, hyp: str) -> float | None:
    r, h = (re.findall(r"[a-z0-9']+", s.lower()) for s in (ref, hyp))
    if not r:
        return None
    d = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (rw != hw))
    return d[len(h)] / len(r)


def norm(text: str | None) -> str:
    return " ".join(re.findall(r"\w+", (text or "").lower()))


def load_dir(folder: Path) -> list[dict]:
    path = folder / "runs.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load(tags: list[str]) -> list[dict]:
    return [r for tag in tags for r in load_dir(RESULTS / tag)]


def summarise(runs: list[dict]) -> dict:
    s: dict = {"calls": len(runs), "errors": sum("error" in r for r in runs)}
    says, codes, cuts = [], [], []
    for r in runs:
        turns = (r.get("brain") or {}).get("turns") or []
        traces = {t.get("id"): t for t in turns}
        by_text = {norm(t.get("question")): t for t in turns if t.get("question")}
        for st in r.get("steps") or []:
            # the brain's turn for this step: by trace id (from reply_done), else by the words (an interrupted reply
            # sends no reply_done)
            brain = traces.get(st.get("reply_trace")) or next(
                (by_text[norm(h)] for h in st.get("heard_as") or [] if norm(h) in by_text), None)
            st = {**st, "_brain": brain, "_noise": bool(r.get("noise"))}
            if st["kind"] == "code":
                codes.append(st)
            else:
                says.append(st)
                if st.get("cut") and "skipped" not in st["cut"]:
                    cuts.append(st)
    clean = [x for x in says if not x.get("talk_over")]
    v2v = [x.get("voice_to_voice_ms") for x in clean]
    s["n_turns"] = len([v for v in v2v if v is not None])
    for q in (0.5, 0.9, 0.99):
        s[f"v2v_p{int(q * 100)}"] = pct(v2v, q)
    s["v2v_mean"] = statistics.mean([v for v in v2v if v is not None]) if s["n_turns"] else None
    s["v2v_clean_p50"] = pct([x.get("voice_to_voice_ms") for x in clean if not x["_noise"]], 0.5)
    s["v2v_noise_p50"] = pct([x.get("voice_to_voice_ms") for x in clean if x["_noise"]], 0.5)
    for lang in ("en", "hi", "hinglish"):
        s[f"v2v_{lang}_p50"] = pct([x.get("voice_to_voice_ms") for x in clean if x["lang"] == lang], 0.5)
    # stages (caller's clock), then the brain's own breakdown and each engine's own numbers
    s["to_words"] = med([x.get("to_words_ms") for x in clean])
    s["brain_first_sentence"] = med([x.get("words_to_first_sentence_ms") for x in clean])
    s["tts_to_ear"] = med([x.get("first_sentence_to_audio_ms") for x in clean])
    bt = [x["_brain"]["timings"] for x in clean if x.get("_brain") and x["_brain"].get("timings")]
    for k in ("understand_ms", "llm_ttft_ms", "first_reply_ms", "total_ms"):
        s[f"brain_{k}"] = med([t.get(k) for t in bt])
    for k in ("endpoint_ms", "stt_ms", "smart_turn_at_ms", "stt_final_ms"):
        s[f"own_{k}"] = med([(x.get("engine_own") or {}).get(k) for x in clean])
    # Pipecat's end of turn: how often Smart Turn said "not finished" and its silence fallback ended the turn anyway
    # (a long wait), and how often our "...and" rule held the turn open
    judged = [x for x in clean if (x.get("engine_own") or {}).get("smart_turn")]
    s["smart_fallback"] = frac(sum("smart_turn_fallback_ms" in x["engine_own"] for x in judged), len(judged)) if judged else None
    s["held"] = sum(bool((x.get("engine_own") or {}).get("held")) for x in clean)
    s["ended_by_ai"] = sum((x.get("engine_own") or {}).get("ended_by") == "ai" for x in clean)
    # turn-taking
    pauses = [x for x in says if x.get("one_turn")]
    s["pause_kept"] = frac(sum(x.get("user_turns") == 1 and not x.get("talk_over") for x in pauses), len(pauses))
    s["talk_over"] = frac(sum(bool(x.get("talk_over")) for x in says), len(says))
    s["split_turns"] = sum(max(0, (x.get("user_turns") or 0) - 1) for x in says)
    s["no_reply"] = sum(x.get("voice_to_voice_ms") is None and not x.get("talk_over") for x in says)
    # the next clip waited for the engine's "reply played" signal; "silence" = the fallback, where it may have talked over
    s["end_by_silence"] = sum(x.get("reply_end_by") == "silence" for x in says + codes)
    # barge-in (only cuts made while the agent was really talking)
    live = [x["cut"] for x in cuts if x["cut"].get("agent_was_talking")]
    stops = [c for c in live if c["should_stop"]]
    keeps = [c for c in live if not c["should_stop"]]
    s["stopped"] = frac(sum(c["interrupted_event"] for c in stops), len(stops))
    stop_ms = [c.get("audio_stop_ms") for c in stops if c["interrupted_event"]]
    s["stop_p50"], s["stop_p90"], s["stop_max"] = pct(stop_ms, 0.5), pct(stop_ms, 0.9), max([m for m in stop_ms if m is not None], default=None)
    s["false_stops"] = frac(sum(c["interrupted_event"] for c in keeps), len(keeps))
    new_q = [x["cut"] for x in cuts if x["cut"].get("expect")]
    s["new_question_v2v_p50"] = pct([c.get("new_voice_to_voice_ms") for c in new_q], 0.5)
    s["cuts_skipped"] = sum(1 for x in says if x.get("cut") and ("skipped" in x["cut"] or not x["cut"].get("agent_was_talking")))
    # correctness
    graded = [x for x in says if x.get("expect")]
    s["intent_ok"] = frac(sum(bool(x["_brain"]) and x["_brain"].get("intent") == x["expect"] for x in graded), len(graded))
    s["intent_unmatched"] = sum(not x["_brain"] for x in graded)
    s["code_ok"] = frac(sum(c.get("auth") in ("verified", "already_verified") for c in codes), len(codes))
    s["code_to_voice_p50"] = pct([c.get("code_to_voice_ms") for c in codes], 0.5)
    w = [wer(CLIPS[x["clip"]][1], " ".join(t or "" for t in x.get("heard_as") or [])) for x in says if x["lang"] == "en"]
    w = [v for v in w if v is not None]
    s["wer_en"] = f"{statistics.mean(w) * 100:.1f}%" if w else "-"
    # audio
    g = [x.get("reply_gaps") for x in says + codes if x.get("reply_gaps")]
    s["replies_with_gap"] = frac(sum(x["gaps_400ms"] > 0 for x in g), len(g))
    s["gaps_per_reply"] = f"{statistics.mean([x['gaps_400ms'] for x in g]):.2f}" if g else "-"
    s["longest_gap_p90"] = pct([x["longest_gap_ms"] for x in g], 0.9)
    s["_mismatch"] = [(x["clip"], x["expect"], (x["_brain"] or {}).get("intent"), x.get("heard_as")) for x in graded
                      if x["_brain"] and x["_brain"].get("intent") != x["expect"]]
    return s


ROWS = [
    ("Latency (caller stops speaking -> first agent audio)", [
        ("v2v_p50", "Voice-to-voice P50", ms), ("v2v_p90", "P90", ms), ("v2v_p99", "P99", ms),
        ("v2v_mean", "Mean", ms), ("n_turns", "Turns measured", str),
        ("v2v_clean_p50", "P50, no noise", ms), ("v2v_noise_p50", "P50, with noise", ms),
        ("v2v_en_p50", "P50 English", ms), ("v2v_hi_p50", "P50 Hindi", ms), ("v2v_hinglish_p50", "P50 Hinglish", ms),
        ("code_to_voice_p50", "Keypad code -> first audio P50", ms), ("new_question_v2v_p50", "Cut-in question -> answer P50", ms)]),
    ("Where the time goes (medians)", [
        ("to_words", "Stop speaking -> words ready (end of turn + STT)", ms),
        ("brain_first_sentence", "Words -> first checked sentence (brain)", ms),
        ("brain_llm_ttft_ms", "   of which: answer LLM first token (brain)", ms),
        ("brain_understand_ms", "   of which: understanding call (runs before 23 Dec)", ms),
        ("tts_to_ear", "First sentence -> caller hears it (TTS + transport)", ms),
        ("own_endpoint_ms", "Engine's own: end-of-turn wait", ms), ("own_stt_ms", "Engine's own: STT", ms),
        ("own_smart_turn_at_ms", "   Smart Turn's verdict, after the caller stopped", ms),
        ("own_stt_final_ms", "   Final words, after the caller stopped", ms),
        ("smart_fallback", "   Turns Smart Turn called unfinished (ended by its silence fallback)", str),
        ("held", "   Turns our '...and' rule held open", str),
        ("ended_by_ai", "   Turns ended early by the brain ('finished')", str)]),
    ("Turn-taking", [
        ("pause_kept", "Paused questions kept as one turn", str), ("talk_over", "Agent spoke while caller still talking", str),
        ("split_turns", "Extra turns (one utterance cut in two)", str), ("no_reply", "No reply heard", str),
        ("end_by_silence", "Replies with no 'played' signal (next clip timed by silence)", str)]),
    ("Interruptions", [
        ("stopped", "Real interruptions: agent stopped", str), ("stop_p50", "Time to go quiet P50", ms),
        ("stop_p90", "Time to go quiet P90", ms), ("stop_max", "Time to go quiet max", ms),
        ("false_stops", "Backchannels ('hmm', 'haan'): agent wrongly stopped", str),
        ("cuts_skipped", "Cut-ins not tested (agent wasn't talking)", str)]),
    ("Correctness", [
        ("intent_ok", "Right intent (brain's record)", str), ("intent_unmatched", "Turns not found in the record", str),
        ("code_ok", "Keypad code verified", str), ("wer_en", "English word error rate", str),
        ("errors", "Calls that failed", str), ("calls", "Calls run", str)]),
    ("Audio", [
        ("replies_with_gap", "Replies with a 0.4 s+ stop inside", str), ("gaps_per_reply", "Stops per reply", str),
        ("longest_gap_p90", "Longest stop P90", ms)]),
]


# Which way is better, for the page's highlighting and the verdict: "low" or "high".
BETTER = {k: "low" for k in ("v2v_p50", "v2v_p90", "v2v_p99", "v2v_mean", "v2v_clean_p50", "v2v_noise_p50",
                             "v2v_en_p50", "v2v_hi_p50", "v2v_hinglish_p50", "code_to_voice_p50",
                             "new_question_v2v_p50", "to_words", "brain_first_sentence", "brain_llm_ttft_ms",
                             "brain_understand_ms", "tts_to_ear", "own_endpoint_ms", "own_stt_ms", "talk_over",
                             "own_smart_turn_at_ms", "own_stt_final_ms", "held",
                             "split_turns", "no_reply", "stop_p50", "stop_p90", "stop_max", "false_stops",
                             "intent_unmatched", "wer_en", "errors", "replies_with_gap", "gaps_per_reply",
                             "longest_gap_p90")}
BETTER.update({k: "high" for k in ("pause_kept", "stopped", "intent_ok", "code_ok")})


def value(x):
    """A summary value as data: "3/4" -> {ok, n, rate}; "12.5%" -> 0.125; "0.50" -> 0.5; numbers as they are."""
    if isinstance(x, str):
        if re.fullmatch(r"\d+/\d+", x):
            ok, n = map(int, x.split("/"))
            return {"ok": ok, "n": n, "rate": ok / n if n else None}
        if x.endswith("%"):
            return float(x[:-1]) / 100
        if x == "-":
            return None
        try:
            return float(x)
        except ValueError:
            return x
    return round(x, 1) if isinstance(x, float) else x


def _rate(v):
    return v.get("rate") if isinstance(v, dict) else v


def verdict(variants: list[dict]) -> dict:
    """Which set-up is best on this run, by a fixed rule (written down before any results):
    1. quality guards: right intent and keypad no worse than the best set-up, agent stops for real interruptions
       no worse than the best by 10 points, and no more wrong stops on backchannels than the fewest + 10 points;
    2. among those that pass, the fastest voice-to-voice P50 wins;
    3. a Pipecat set-up is worth switching to only if, against the built-in engine, P50 is at least 150 ms better,
       P90 no more than 200 ms worse, intent the same or better and wrong stops no higher.
    A phone-line variant (the same set-up on simulated 8 kHz G.711 audio) is a condition, not a set-up to choose, so it
    is left out of the verdict and compared on the page instead."""
    by = {v["key"]: v["metrics"] for v in variants if not v.get("line")}
    if not by:
        return {}

    def best(key, how):
        vals = [_rate(m.get(key)) for m in by.values() if _rate(m.get(key)) is not None]
        return (max(vals) if how == "high" else min(vals)) if vals else None

    top_intent, top_code = best("intent_ok", "high"), best("code_ok", "high")
    top_stop, low_false = best("stopped", "high"), best("false_stops", "low")
    checks = {}
    for key, m in by.items():
        why = []
        if top_intent is not None and (_rate(m.get("intent_ok")) or 0) < top_intent - 1e-9:
            why.append("fewer right intents than the best")
        if top_code is not None and (_rate(m.get("code_ok")) or 0) < top_code - 1e-9:
            why.append("keypad code verified less often")
        if top_stop is not None and _rate(m.get("stopped")) is not None and _rate(m.get("stopped")) < top_stop - 0.1:
            why.append("stopped for fewer real interruptions")
        if low_false is not None and _rate(m.get("false_stops")) is not None and _rate(m.get("false_stops")) > low_false + 0.1:
            why.append("stopped wrongly on more backchannels")
        if m.get("errors"):
            why.append(f"{m['errors']} call(s) failed")
        checks[key] = why
    passing = [k for k, why in checks.items() if not why and by[k].get("v2v_p50") is not None]
    winner = min(passing, key=lambda k: by[k]["v2v_p50"]) if passing else None
    switch = {}
    base = by.get("builtin")
    for key, m in by.items():
        if key == "builtin" or not base or m.get("v2v_p50") is None or base.get("v2v_p50") is None:
            continue
        p50 = base["v2v_p50"] - m["v2v_p50"]
        p90 = (m.get("v2v_p90") or 0) - (base.get("v2v_p90") or 0)
        rules = {"p50_150ms_better": p50 >= 150, "p90_not_200ms_worse": p90 <= 200,
                 "intent_not_worse": (_rate(m.get("intent_ok")) or 0) >= (_rate(base.get("intent_ok")) or 0) - 1e-9,
                 "false_stops_not_higher": (_rate(m.get("false_stops")) or 0) <= (_rate(base.get("false_stops")) or 0) + 1e-9}
        switch[key] = {"p50_gain_ms": round(p50), "p90_change_ms": round(p90), "rules": rules,
                       "worth_switching": all(rules.values())}
    return {"winner": winner, "failed_guards": checks, "against_builtin": switch,
            "turns_measured": min((m.get("n_turns") or 0) for m in by.values()),
            "rule": " ".join(verdict.__doc__.split("\n", 1)[1].split())}


def _step(st: dict) -> dict:
    """What the page shows for one turn of one call."""
    keep = ("step", "kind", "clip", "lang", "expect", "at_s", "heard_as", "user_turns", "talk_over", "voice_to_voice_ms",
            "to_words_ms", "words_to_first_sentence_ms", "first_sentence_to_audio_ms", "reply_gaps", "auth",
            "code_to_voice_ms", "error", "one_turn", "reply_end_by")
    out = {k: st.get(k) for k in keep if st.get(k) is not None}
    if st.get("clip") in CLIPS:
        out["words"] = CLIPS[st["clip"]][1]
    brain = st.get("_brain") or {}
    if brain:
        out["intent"] = brain.get("intent")
        out["brain_ms"] = {k: (brain.get("timings") or {}).get(k) for k in ("understand_ms", "llm_ttft_ms", "first_reply_ms")}
    if st.get("cut"):
        c = st["cut"]
        out["cut"] = {k: c.get(k) for k in ("clip", "should_stop", "after_s", "interrupted_event", "audio_stop_ms",
                                             "agent_was_talking", "skipped", "expect", "new_voice_to_voice_ms")}
        if c.get("clip") in CLIPS:
            out["cut"]["words"] = CLIPS[c["clip"]][1]
    return out


def _attach_brain(run: dict) -> list[dict]:
    turns = (run.get("brain") or {}).get("turns") or []
    traces = {t.get("id"): t for t in turns}
    by_text = {norm(t.get("question")): t for t in turns if t.get("question")}
    out = []
    for st in run.get("steps") or []:
        brain = traces.get(st.get("reply_trace")) or next(
            (by_text[norm(h)] for h in st.get("heard_as") or [] if norm(h) in by_text), None)
        out.append({**st, "_brain": brain})
    return out


def build_summary(runs: list[dict], meta: dict | None = None) -> dict:
    """Everything the /voicetest page needs, from runs.jsonl (and meta.json)."""
    meta = meta or {}
    order = list((meta.get("variants") or {}).keys()) or list(LABELS)
    groups: dict[str, list] = {}
    for r in runs:
        groups.setdefault(r.get("variant") or ("builtin" if r["engine"] != "pipecat" else "pipecat"), []).append(r)
    keys = [k for k in order if k in groups] + [k for k in groups if k not in order]
    variants = []
    for key in keys:
        m = summarise(groups[key])
        mismatches = m.pop("_mismatch")
        info = (meta.get("variants") or {}).get(key) or {}
        variants.append({"key": key, "label": info.get("label") or LABELS.get(key, key), "engine": info.get("engine"),
                         "modes": info.get("modes"), "line": info.get("line"), "metrics": {k: value(v) for k, v in m.items()},
                         "wrong_intents": [{"clip": c, "expected": e, "got": g, "heard_as": h} for c, e, g, h in mismatches]})
    calls: dict[str, dict] = {}
    for r in runs:
        c = calls.setdefault(r["call"], {"id": r["call"], "what": r.get("what"), "lang": r.get("lang"),
                                        "noise": r.get("noise"), "runs": []})
        c["runs"].append({"variant": r.get("variant") or ("builtin" if r["engine"] != "pipecat" else "pipecat"),
                          "rep": r.get("rep", 0), "wav": r.get("wav"), "seconds": r.get("seconds"),
                          "error": r.get("error"), "session_id": r.get("session_id"),
                          "steps": [_step(st) for st in _attach_brain(r)]})
    rows = [{"title": title, "rows": [{"key": k, "label": text, "unit": "ms" if fmt is ms else "",
                                       "better": BETTER.get(k)} for k, text, fmt in rs]} for title, rs in ROWS]
    return {"tag": meta.get("tag"), "meta": meta, "variants": variants, "rows": rows,
            "verdict": verdict(variants), "calls": sorted(calls.values(), key=lambda c: c["id"])}


def markdown(runs: list[dict], tags: list[str]) -> str:
    groups: dict[str, list] = {}
    for r in runs:
        groups.setdefault(label(r), []).append(r)
    sums = {g: summarise(rs) for g, rs in groups.items()}
    names = list(sums)
    lines = [f"# Voice set-ups compared ({', '.join(tags)})", ""]
    for title, rows in ROWS:
        lines += [f"## {title}", "", "| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
        for key, text, fmt in rows:
            lines.append(f"| {text} | " + " | ".join(fmt(sums[n].get(key)) if sums[n].get(key) is not None else "-"
                                                     for n in names) + " |")
        lines.append("")
    n = max((s["n_turns"] for s in sums.values()), default=0)
    if n < 100:
        lines.append(f"P99 from {n} turns is close to the maximum: run more repeats (--repeat) before trusting it.\n")
    for name, s in sums.items():
        if s["_mismatch"]:
            lines.append(f"**{name}: wrong intents**")
            lines += [f"- {clip}: expected {exp}, got {got}; heard as {heard}" for clip, exp, got, heard in s["_mismatch"]]
            lines.append("")
    v = build_summary(runs)["verdict"]
    if v:
        lines += ["## Verdict (fixed rule)", "", f"Best on this run: **{LABELS.get(v['winner'], v['winner']) or 'none passed the quality checks'}**", ""]
        for key, why in v["failed_guards"].items():
            if why:
                lines.append(f"- {LABELS.get(key, key)}: {'; '.join(why)}")
        for key, x in v["against_builtin"].items():
            lines.append(f"- {LABELS.get(key, key)} vs built-in: P50 {x['p50_gain_ms']:+d} ms faster, P90 {x['p90_change_ms']:+d} ms;"
                         f" worth switching: {'yes' if x['worth_switching'] else 'no'}")
    return "\n".join(lines)


def main() -> None:
    tags = sys.argv[1:] or sorted(p.name for p in RESULTS.iterdir() if (p / "runs.jsonl").exists())[-1:]
    runs = load(tags)
    text = markdown(runs, tags)
    print(text)
    folder = RESULTS / tags[0]
    (folder / "report.md").write_text(text, encoding="utf-8")
    meta_path = folder / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {"tag": tags[0]}
    (folder / "summary.json").write_text(json.dumps(build_summary(runs, meta), ensure_ascii=False, indent=1,
                                                    default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
