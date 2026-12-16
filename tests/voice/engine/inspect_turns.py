"""Every timed turn of a voice-test run, side by side: what was heard, how the turn ended, and where the time went.
Reads only the run's runs.jsonl (no calls, no LLM).

    python tests/voice/engine/inspect_turns.py brain/data/voicetest/pick-1 [--calls C09,C15]

Columns (ms, from the moment the caller's clip ended):
  caller   voice-to-voice heard on the caller's side (what the report shows)
  engine   the engine's own voice-to-voice (its speech end -> its first reply audio sent), from turn_metrics
  gap      caller - engine: time outside the engine's own clock (audio in and out, buffering, measuring)
  words    the engine's words reached the caller (user event)
  brain    words -> the first sentence's text reached the caller
  ear      first sentence text -> first loud reply audio at the caller
  st       Smart Turn verdict / probability / when (ms after the caller stopped); held: our wait; ai: the brain ended it
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path


def med(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.median(xs)) if xs else None


def main() -> None:
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    folder = Path(args[0])
    calls = set(args[args.index("--calls") + 1].split(",")) if "--calls" in args else None
    rows = [json.loads(line) for line in (folder / "runs.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    per_variant: dict[str, dict[str, list]] = {}
    print(f"{'call':5} {'variant':20} {'#':>2} {'caller':>6} {'engine':>6} {'gap':>5} {'words':>5} {'brain':>5} {'ear':>5} "
          f"{'turns':>5} {'over':>4}  st / held / ai  | heard")
    for r in rows:
        if calls and r.get("call") not in calls:
            continue
        for s in r.get("steps", []):
            if s.get("kind") != "say":
                continue
            own = s.get("engine_own") or {}
            caller, engine = s.get("voice_to_voice_ms"), own.get("voice_to_voice_ms")
            gap = caller - engine if isinstance(caller, int) and isinstance(engine, int) else None
            v = per_variant.setdefault(r["variant"], {"gap": [], "ear": [], "words": [], "brain": [], "engine": []})
            v["gap"].append(gap); v["ear"].append(s.get("first_sentence_to_audio_ms")); v["engine"].append(engine)
            v["words"].append(s.get("to_words_ms")); v["brain"].append(s.get("words_to_first_sentence_ms"))
            st = own.get("smart_turn")
            turn = (f"{st}/{own.get('smart_turn_prob')}/{own.get('smart_turn_at_ms')}" if st else "-") + \
                   (f" fb{own['smart_turn_fallback_ms']}" if own.get("smart_turn_fallback_ms") else "") + \
                   (f" held:{own['held']}" if own.get("held") else "") + (" ai" if own.get("ended_by_ai") else "")
            heard = " || ".join(t or "" for t in (s.get("heard_as") or []))
            print(f"{r['call']:5} {r['variant'][:20]:20} {s.get('step', ''):>2} {caller or '-':>6} {engine or '-':>6} "
                  f"{gap if gap is not None else '-':>5} {s.get('to_words_ms') or '-':>5} "
                  f"{s.get('words_to_first_sentence_ms') or '-':>5} {s.get('first_sentence_to_audio_ms') or '-':>5} "
                  f"{s.get('user_turns', '-'):>5} {'yes' if s.get('talk_over') else '':>4}  {turn:14} | {heard[:90]}")
    print("\nMedians per set-up (ms):")
    for name, v in per_variant.items():
        print(f"  {name:22} engine v2v {med(v['engine'])}  caller-engine gap {med(v['gap'])}  words {med(v['words'])}  "
              f"brain {med(v['brain'])}  first sentence->ear {med(v['ear'])}")


if __name__ == "__main__":
    main()
