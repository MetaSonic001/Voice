"use client";

// The three voice set-ups compared on the same recorded calls (voicetest/run.py): built-in (Silero + our rules),
// Pipecat with Smart Turn, and Pipecat with Sarvam's own VAD. All three use the same Sarvam WebSocket STT and TTS and
// the same brain, so the differences are turn-taking only. The page reads the files the runner writes (through the
// brain, read only); nothing here starts a test. Colour carries meaning only (green = best / passes, red = fails);
// the set-ups are told apart by their names, never by colour.
import { Check, ChevronDown, ChevronRight, Crown, Headphones, Play, RefreshCw, Scale, TriangleAlert, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  voicetest, type VtCall, type VtCallRun, type VtRate, type VtRowDef, type VtRun, type VtRunRow, type VtStep,
  type VtValue, type VtVariant,
} from "@/lib/api";
import { cn } from "@/lib/utils";

const isRate = (v: VtValue): v is VtRate => typeof v === "object" && v !== null && "n" in v;
const num = (v: VtValue): number | null => (isRate(v) ? v.rate : typeof v === "number" ? v : null);
const when = (iso?: string) => (iso ? new Date(iso).toLocaleString() : "");
const PCT_KEYS = new Set(["wer_en"]);

function show(v: VtValue | undefined, row?: Pick<VtRowDef, "key" | "unit">) {
  if (v === null || v === undefined || v === "") return "-";
  if (isRate(v)) return v.n ? `${v.ok}/${v.n}` : "-";
  if (typeof v === "number") {
    if (row && PCT_KEYS.has(row.key)) return `${(v * 100).toFixed(1)}%`;
    return `${Math.round(v * 10) / 10}${row?.unit === "ms" ? " ms" : ""}`;
  }
  return String(v);
}

/** The best set-up(s) on one row: lowest or highest value, ties included. Fewer than two values: none. */
function bestOf(variants: VtVariant[], row: VtRowDef): Set<string> {
  if (!row.better) return new Set();
  const vals = variants.map((v) => [v.key, num(v.metrics[row.key])] as const).filter((x): x is readonly [string, number] => x[1] !== null);
  if (vals.length < 2) return new Set();
  const target = row.better === "low" ? Math.min(...vals.map((x) => x[1])) : Math.max(...vals.map((x) => x[1]));
  if (vals.every((x) => x[1] === target)) return new Set();
  return new Set(vals.filter((x) => Math.abs(x[1] - target) < 1e-9).map((x) => x[0]));
}

// ───────── headline ─────────

function Kpi({ v, winner, base }: { v: VtVariant; winner: boolean; base: VtVariant | undefined }) {
  const m = v.metrics;
  const p50 = num(m.v2v_p50);
  const delta = base && base.key !== v.key && p50 !== null && num(base.metrics.v2v_p50) !== null ? p50 - (num(base.metrics.v2v_p50) as number) : null;
  return (
    <Card className={cn("min-w-0", winner && "border-success ring-1 ring-success/40")}>
      <CardHeader className="pb-2">
        <CardDescription className="flex min-w-0 items-center gap-1.5">
          <span className="truncate" title={v.label}>{v.label}</span>
          {winner && <Badge className="shrink-0 gap-1 bg-success text-white"><Crown className="size-3" /> best</Badge>}
        </CardDescription>
        <CardTitle className="text-3xl tabular-nums">{show(m.v2v_p50, { key: "v2v_p50", unit: "ms" })}</CardTitle>
        <p className="text-xs text-muted-foreground">
          voice-to-voice P50{delta !== null && (
            <span className={cn("ml-1 tabular-nums", delta < 0 ? "text-success" : delta > 0 ? "text-destructive" : "")}>
              ({delta > 0 ? "+" : ""}{Math.round(delta)} ms vs built-in)
            </span>)}
        </p>
      </CardHeader>
      <CardContent className="grid grid-cols-2 gap-x-3 gap-y-1 text-sm">
        <span className="text-muted-foreground">P90 / P99</span>
        <span className="tabular-nums">{show(m.v2v_p90, { key: "", unit: "ms" })} / {show(m.v2v_p99, { key: "", unit: "ms" })}</span>
        <span className="text-muted-foreground">Right intent</span><span className="tabular-nums">{show(m.intent_ok)}</span>
        <span className="text-muted-foreground">Stopped when cut off</span><span className="tabular-nums">{show(m.stopped)}</span>
        <span className="text-muted-foreground">Wrong stops</span><span className="tabular-nums">{show(m.false_stops)}</span>
        <span className="text-muted-foreground">Talked over caller</span><span className="tabular-nums">{show(m.talk_over)}</span>
        <span className="text-muted-foreground">Turns timed</span><span className="tabular-nums">{show(m.n_turns)}</span>
      </CardContent>
    </Card>
  );
}

function Verdict({ run }: { run: VtRun }) {
  const v = run.verdict;
  const label = (k: string) => run.variants.find((x) => x.key === k)?.label ?? k;
  const RULES: Record<string, string> = { p50_150ms_better: "P50 at least 150 ms faster", p90_not_200ms_worse: "P90 no more than 200 ms slower",
    intent_not_worse: "Right intent no worse", false_stops_not_higher: "Wrong stops no higher" };
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="flex flex-wrap items-center gap-2 text-base">
          Verdict on this run:
          {v.winner ? <span className="flex items-center gap-1"><Crown className="size-4 text-success" /> {label(v.winner)}</span>
            : <span className="text-warning">no set-up passed every quality check</span>}
        </CardTitle>
        <CardDescription>{v.rule}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {v.turns_measured < 100 && (
          <p className="flex items-start gap-1.5 text-warning"><TriangleAlert className="mt-0.5 size-4 shrink-0" />
            Only {v.turns_measured} timed turns per set-up: P99 is close to the slowest single turn. Run with --repeat 3 or more before deciding.</p>
        )}
        <div className="grid gap-3 md:grid-cols-3">
          {run.variants.map((x) => {
            const why = v.failed_guards[x.key] ?? [];
            const sw = v.against_builtin[x.key];
            return (
              <div key={x.key} className="min-w-0 space-y-1 rounded-lg border p-3">
                <div className="truncate font-medium" title={x.label}>{x.label}</div>
                {why.length === 0 ? <div className="flex items-center gap-1 text-success"><Check className="size-4" /> passes the quality checks</div>
                  : why.map((w) => <div key={w} className="flex items-start gap-1 text-destructive"><X className="mt-0.5 size-4 shrink-0" /> {w}</div>)}
                {sw && (
                  <div className="space-y-0.5 pt-1">
                    <div className="text-muted-foreground">Against the built-in engine</div>
                    {Object.entries(sw.rules).map(([k, ok]) => (
                      <div key={k} className={cn("flex items-center gap-1", ok ? "text-success" : "text-destructive")}>
                        {ok ? <Check className="size-3.5" /> : <X className="size-3.5" />} {RULES[k] ?? k}
                      </div>
                    ))}
                    <div className="tabular-nums text-muted-foreground">P50 {sw.p50_gain_ms >= 0 ? `${sw.p50_gain_ms} ms faster` : `${-sw.p50_gain_ms} ms slower`},
                      P90 {sw.p90_change_ms > 0 ? `+${sw.p90_change_ms}` : sw.p90_change_ms} ms</div>
                    <div className={cn("font-medium", sw.worth_switching ? "text-success" : "")}>
                      {sw.worth_switching ? "Worth switching to" : "Not worth switching to"}</div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}

// ───────── charts (greyscale; every mark is labelled, hover shows the number) ─────────

const STAGES = [
  { key: "to_words", label: "End of turn + speech-to-text", shade: "bg-foreground/75" },
  { key: "brain_first_sentence", label: "Brain: first checked sentence", shade: "bg-foreground/45" },
  { key: "tts_to_ear", label: "Text-to-speech + network to the ear", shade: "bg-foreground/20" },
];

function StageBars({ variants }: { variants: VtVariant[] }) {
  const totals = variants.map((v) => STAGES.reduce((s, st) => s + (num(v.metrics[st.key]) ?? 0), 0));
  const max = Math.max(1, ...totals);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        {STAGES.map((s) => <span key={s.key} className="flex items-center gap-1.5"><span className={cn("size-3 rounded-sm", s.shade)} />{s.label}</span>)}
      </div>
      {variants.map((v, i) => (
        <div key={v.key} className="space-y-1">
          <div className="flex items-baseline justify-between gap-2 text-sm">
            <span className="min-w-0 truncate">{v.label}</span>
            <span className="shrink-0 tabular-nums text-muted-foreground">{Math.round(totals[i])} ms</span>
          </div>
          <div className="flex h-5 w-full gap-0.5" role="img" aria-label={`${v.label}: ${STAGES.map((s) => `${s.label} ${show(v.metrics[s.key], { key: s.key, unit: "ms" })}`).join(", ")}`}>
            {STAGES.map((s) => {
              const val = num(v.metrics[s.key]) ?? 0;
              return val > 0 ? (
                <div key={s.key} title={`${s.label}: ${Math.round(val)} ms`} style={{ width: `${(val / max) * 100}%` }}
                  className={cn("h-full first:rounded-l last:rounded-r", s.shade)} />
              ) : null;
            })}
          </div>
        </div>
      ))}
      <p className="text-xs text-muted-foreground">Medians of each stage, measured from the caller&apos;s side, so the parts may not add up exactly to the P50.</p>
    </div>
  );
}

function Spread({ run }: { run: VtRun }) {
  const series = run.variants.map((v) => ({
    v, xs: run.calls.flatMap((c) => c.runs.filter((r) => r.variant === v.key).flatMap((r) => r.steps))
      .filter((s) => s.kind === "say" && !s.talk_over && typeof s.voice_to_voice_ms === "number")
      .map((s) => s.voice_to_voice_ms as number),
  }));
  const all = series.flatMap((s) => s.xs);
  if (!all.length) return <p className="text-sm text-muted-foreground">No timed turns yet.</p>;
  const hi = Math.max(...all) * 1.05;
  const pos = (x: number) => `${(x / hi) * 100}%`;
  const ticks = [0, 500, 1000, 1500, 2000, 3000, 4000, 6000, 8000].filter((t) => t <= hi);
  return (
    <div className="space-y-3">
      {series.map(({ v, xs }) => {
        const p50 = num(v.metrics.v2v_p50), p90 = num(v.metrics.v2v_p90);
        return (
          <div key={v.key} className="space-y-1">
            <div className="flex items-baseline justify-between gap-2 text-sm">
              <span className="min-w-0 truncate">{v.label}</span>
              <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{xs.length} turns</span>
            </div>
            <div className="relative h-7 rounded bg-muted">
              {xs.map((x, i) => (
                <span key={i} title={`${x} ms`} style={{ left: pos(x) }}
                  className="absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-foreground/40 ring-2 ring-muted hover:bg-foreground" />
              ))}
              {p50 !== null && <span title={`P50 ${p50} ms`} style={{ left: pos(p50) }} className="absolute inset-y-0 w-0.5 bg-foreground" />}
              {p90 !== null && <span title={`P90 ${p90} ms`} style={{ left: pos(p90) }} className="absolute inset-y-0 w-0.5 bg-foreground/50" />}
            </div>
          </div>
        );
      })}
      <div className="relative h-4 text-[10px] tabular-nums text-muted-foreground">
        {ticks.map((t) => <span key={t} style={{ left: pos(t) }} className="absolute -translate-x-1/2">{t >= 1000 ? `${t / 1000}s` : t}</span>)}
      </div>
      <p className="text-xs text-muted-foreground">Each dot is one turn (caller stops → first agent audio). Solid line P50, faint line P90. Hover a dot for its time.</p>
    </div>
  );
}

// ───────── the full table ─────────

function Compare({ run }: { run: VtRun }) {
  const base = run.variants.find((v) => v.key === "builtin");
  return (
    <Tabs defaultValue={run.rows[0]?.title}>
      <TabsList className="flex h-auto flex-wrap justify-start">
        {run.rows.map((s) => <TabsTrigger key={s.title} value={s.title} className="text-xs sm:text-sm">{s.title.replace(/ \(.*\)$/, "")}</TabsTrigger>)}
      </TabsList>
      {run.rows.map((section) => (
        <TabsContent key={section.title} value={section.title}>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="sticky left-0 min-w-44 bg-card">{section.title}</TableHead>
                  {run.variants.map((v) => <TableHead key={v.key} className="min-w-32 whitespace-normal">{v.label}</TableHead>)}
                </TableRow>
              </TableHeader>
              <TableBody>
                {section.rows.map((row) => {
                  const best = bestOf(run.variants, row);
                  return (
                    <TableRow key={row.key}>
                      <TableCell className="sticky left-0 bg-card whitespace-normal">{row.label}</TableCell>
                      {run.variants.map((v) => {
                        const val = num(v.metrics[row.key]);
                        const b = base && v.key !== base.key && row.unit === "ms" ? num(base.metrics[row.key]) : null;
                        return (
                          <TableCell key={v.key} className={cn("tabular-nums", best.has(v.key) && "font-medium text-success")}>
                            {best.has(v.key) && <Check className="mr-1 inline size-3.5" aria-label="best" />}
                            {show(v.metrics[row.key], row)}
                            {val !== null && b !== null && val !== b && (
                              <span className="ml-1 text-xs text-muted-foreground">({val > b ? "+" : ""}{Math.round(val - b)})</span>)}
                          </TableCell>
                        );
                      })}
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
        </TabsContent>
      ))}
    </Tabs>
  );
}

// ───────── calls, turn by turn, with the recordings ─────────

function median(xs: number[]) {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  return s[Math.floor((s.length - 1) / 2)];
}

function callP50(run: VtCallRun[] | undefined) {
  return median((run ?? []).flatMap((r) => r.steps).filter((s) => s.kind === "say" && s.voice_to_voice_ms && !s.talk_over)
    .map((s) => s.voice_to_voice_ms as number));
}

function problems(runs: VtCallRun[]): number {
  return runs.reduce((n, r) => n + (r.error ? 1 : 0) + r.steps.filter((s) =>
    (s.expect && s.intent && s.expect !== s.intent) || s.talk_over || (s.cut && s.cut.agent_was_talking && s.cut.should_stop !== s.cut.interrupted_event)).length, 0);
}

function StepView({ s, onPlay }: { s: VtStep; onPlay?: (at: number) => void }) {
  if (s.kind === "code") {
    return (
      <div className="rounded-md border p-2 text-sm">
        <div className="flex items-center justify-between gap-2">
          <span>Keypad code → <span className={s.auth === "verified" || s.auth === "already_verified" ? "text-success" : "text-destructive"}>{s.auth ?? s.error ?? "?"}</span></span>
          {onPlay && s.at_s !== undefined && <Button size="sm" variant="ghost" className="h-6 px-1.5" onClick={() => onPlay(s.at_s as number)}><Play className="size-3" /></Button>}
        </div>
        <div className="text-xs tabular-nums text-muted-foreground">code → first audio {s.code_to_voice_ms ?? "-"} ms</div>
      </div>
    );
  }
  const wrongIntent = s.expect && s.intent && s.expect !== s.intent;
  const c = s.cut;
  const cutOk = c && c.agent_was_talking ? c.should_stop === c.interrupted_event : null;
  return (
    <div className="space-y-1 rounded-md border p-2 text-sm">
      <div className="flex items-start justify-between gap-2">
        <span className="min-w-0 break-words">&ldquo;{s.words}&rdquo;</span>
        {onPlay && s.at_s !== undefined && <Button size="sm" variant="ghost" className="h-6 shrink-0 px-1.5" title="Play from here" onClick={() => onPlay(s.at_s as number)}><Play className="size-3" /></Button>}
      </div>
      {s.heard_as && s.heard_as.length > 0 && (
        <div className="break-words text-xs text-muted-foreground">heard: {s.heard_as.join(" | ")}{(s.user_turns ?? 1) > 1 && <span className="text-warning"> (split into {s.user_turns} turns)</span>}</div>
      )}
      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs tabular-nums">
        <span className="font-medium">{s.voice_to_voice_ms ?? "-"} ms</span>
        <span className="text-muted-foreground">words {s.to_words_ms ?? "-"} · brain {s.words_to_first_sentence_ms ?? "-"} · voice {s.first_sentence_to_audio_ms ?? "-"}</span>
      </div>
      <div className="flex flex-wrap gap-1">
        {s.expect && <Badge variant="outline" className={cn(wrongIntent ? "border-destructive text-destructive" : "border-success text-success")}>
          {wrongIntent ? `intent ${s.intent} (expected ${s.expect})` : `intent ${s.intent ?? "?"}`}</Badge>}
        {s.talk_over && <Badge variant="outline" className="border-destructive text-destructive">talked over the caller</Badge>}
        {s.reply_gaps && s.reply_gaps.gaps_400ms > 0 && <Badge variant="outline" className="border-warning text-warning">{s.reply_gaps.gaps_400ms} stop(s) in reply</Badge>}
      </div>
      {c && (
        <div className="break-words text-xs">
          <span className="text-muted-foreground">cut in after {c.after_s}s with &ldquo;{c.words ?? c.clip}&rdquo;: </span>
          {c.skipped || !c.agent_was_talking ? <span className="text-muted-foreground">not tested ({c.skipped ?? "agent was not talking"})</span>
            : <span className={cutOk ? "text-success" : "text-destructive"}>
                {c.interrupted_event ? `stopped in ${c.audio_stop_ms ?? "?"} ms` : "kept talking"}{c.should_stop ? " (should stop)" : " (should keep talking)"}
              </span>}
          {c.new_voice_to_voice_ms != null && <span className="text-muted-foreground"> · new question answered in {c.new_voice_to_voice_ms} ms</span>}
        </div>
      )}
    </div>
  );
}

/** One call's recording: loaded on first use, then "play from this turn" seeks within it. */
function useRecording(tag: string, run: VtCallRun | undefined) {
  const [url, setUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const ref = useRef<HTMLAudioElement>(null);
  const pending = useRef<number | null>(null);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);

  async function load(at?: number) {
    if (!run?.wav) return;
    if (url && ref.current) {
      if (at !== undefined) ref.current.currentTime = Math.max(0, at - 0.3);
      void ref.current.play();
      return;
    }
    setLoading(true);
    try {
      pending.current = at ?? 0;
      setUrl(URL.createObjectURL(await voicetest.audio(tag, run.wav)));
    } catch (e) {
      toast.error(`Recording: ${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }

  return {
    play: (at: number) => void load(at),
    node: (
      <div className="space-y-1">
        {url ? (
          <audio ref={ref} src={url} controls className="h-9 w-full" onLoadedMetadata={(e) => {
            if (pending.current !== null) { e.currentTarget.currentTime = Math.max(0, pending.current - 0.3); void e.currentTarget.play(); pending.current = null; }
          }} />
        ) : (
          <Button size="sm" variant="outline" disabled={!run?.wav || loading} onClick={() => void load()}>
            <Headphones className="size-4" /> {loading ? "Loading…" : "Listen"}
          </Button>
        )}
        <p className="text-[11px] text-muted-foreground">Left ear: the caller as sent. Right ear: the agent as the caller heard it.</p>
      </div>
    ),
  };
}

function RunColumn({ tag, label, run }: { tag: string; label: string; run: VtCallRun | undefined }) {
  const rec = useRecording(tag, run);
  return (
    <div className="min-w-0 space-y-2">
      <div className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 truncate font-medium" title={label}>{label}</span>
        {run?.seconds && <span className="shrink-0 text-xs text-muted-foreground">{Math.round(run.seconds)} s</span>}
      </div>
      {!run ? <p className="text-sm text-muted-foreground">Not run.</p> : (
        <>
          {run.error && <p className="break-words text-sm text-destructive">{run.error}</p>}
          {rec.node}
          {run.steps.map((s) => <StepView key={s.step} s={s} onPlay={run.wav ? rec.play : undefined} />)}
        </>
      )}
    </div>
  );
}

function CallRow({ call, run, open, onToggle }: { call: VtCall; run: VtRun; open: boolean; onToggle: () => void }) {
  const [rep, setRep] = useState(0);
  const reps = Math.max(1, ...call.runs.map((r) => r.rep + 1));
  const bad = problems(call.runs);
  const values = run.variants.map((v) => callP50(call.runs.filter((r) => r.variant === v.key)));
  const valid = values.filter((x): x is number => x !== null);
  const fastest = valid.length > 1 ? Math.min(...valid) : null;
  return (
    <>
      <TableRow className="cursor-pointer" onClick={onToggle} aria-expanded={open}>
        <TableCell className="sticky left-0 bg-card">
          <div className="flex items-start gap-1.5">
            {open ? <ChevronDown className="mt-0.5 size-4 shrink-0" /> : <ChevronRight className="mt-0.5 size-4 shrink-0" />}
            <div className="min-w-0">
              <div className="font-medium">{call.id}</div>
              <div className="whitespace-normal text-xs text-muted-foreground">{call.what}</div>
            </div>
          </div>
        </TableCell>
        <TableCell className="text-xs">{call.lang}{call.noise && <div className="text-muted-foreground">{call.noise[0]} {call.noise[1]} dB</div>}</TableCell>
        {values.map((x, i) => (
          <TableCell key={run.variants[i].key} className={cn("tabular-nums", x !== null && x === fastest && "font-medium text-success")}>
            {x === null ? "-" : `${x} ms`}</TableCell>
        ))}
        <TableCell>{bad ? <Badge variant="outline" className="border-destructive text-destructive">{bad}</Badge> : <Check className="size-4 text-success" aria-label="no problems" />}</TableCell>
      </TableRow>
      {open && (
        <TableRow className="hover:bg-transparent">
          <TableCell colSpan={3 + run.variants.length} className="whitespace-normal bg-muted/30 p-3">
            {reps > 1 && (
              <div className="mb-2 flex flex-wrap items-center gap-1 text-sm">
                Repeat {Array.from({ length: reps }, (_, i) => (
                  <Button key={i} size="sm" variant={rep === i ? "secondary" : "ghost"} className="h-7 px-2" onClick={() => setRep(i)}>{i + 1}</Button>))}
              </div>
            )}
            <div className="grid gap-4 lg:grid-cols-3">
              {run.variants.map((v) => (
                <RunColumn key={`${v.key}-${rep}`} tag={run.tag} label={v.label}
                  run={call.runs.find((r) => r.variant === v.key && r.rep === rep)} />
              ))}
            </div>
          </TableCell>
        </TableRow>
      )}
    </>
  );
}

function Calls({ run }: { run: VtRun }) {
  const [open, setOpen] = useState<string | null>(null);
  const [only, setOnly] = useState(false);
  const calls = only ? run.calls.filter((c) => problems(c.runs) > 0) : run.calls;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" variant={only ? "secondary" : "outline"} onClick={() => setOnly(!only)}>
          <TriangleAlert className="size-4" /> Only calls with problems
        </Button>
        <span className="text-xs text-muted-foreground">Open a call to compare the three side by side, turn by turn, and listen.</span>
      </div>
      <div className="overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="sticky left-0 min-w-48 bg-card">Call</TableHead>
              <TableHead>Lang</TableHead>
              {run.variants.map((v) => <TableHead key={v.key} className="min-w-28 whitespace-normal">{v.label}<div className="text-[11px] font-normal">P50</div></TableHead>)}
              <TableHead>Problems</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {calls.map((c) => <CallRow key={c.id} call={c} run={run} open={open === c.id} onToggle={() => setOpen(open === c.id ? null : c.id)} />)}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

// ───────── page ─────────

function Setup({ run }: { run: VtRun }) {
  const brain = (run.meta.engines?.brain ?? {}) as Record<string, unknown>;
  const pipecat = ((run.meta.engines?.pipecat ?? {}) as { modes?: Record<string, unknown> }).modes ?? {};
  const fmt = (x: unknown) => (x === undefined || x === null ? "-" : typeof x === "object" ? JSON.stringify(x) : String(x));
  return (
    <div className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
      <span className="text-muted-foreground">Built-in speech</span>
      <span className="min-w-0 break-words">STT {fmt(brain.stt)} · TTS {fmt(brain.tts)}</span>
      <span className="text-muted-foreground">Pipecat speech</span>
      <span className="min-w-0 break-words">STT {fmt(pipecat.stt)} · TTS {fmt(pipecat.tts)}</span>
      <span className="text-muted-foreground">Calls</span>
      <span>{run.meta.calls?.length ?? run.calls.length} calls × {run.variants.length} set-ups × {run.meta.repeat ?? 1} repeat(s)</span>
      <span className="text-muted-foreground">When</span>
      <span>{when(run.meta.started)}{run.meta.finished ? ` → ${when(run.meta.finished)}` : <Badge variant="secondary" className="ml-2">still running</Badge>}</span>
    </div>
  );
}

export default function VoiceTestPage() {
  const [runs, setRuns] = useState<VtRunRow[] | null>(null);
  const [tag, setTag] = useState<string>("");
  const [run, setRun] = useState<VtRun | null>(null);
  const [error, setError] = useState("");

  const loadRuns = useCallback(async () => {
    try {
      const rows = await voicetest.runs();
      setRuns(rows);
      setTag((t) => t || rows[0]?.tag || "");
      setError("");
    } catch (e) {
      setError(`Cannot reach the brain API: ${(e as Error).message}`);
    }
  }, []);
  useEffect(() => void loadRuns(), [loadRuns]);

  const loadRun = useCallback(async (t: string) => {
    if (!t) return;
    setRun(null);
    try {
      setRun(await voicetest.run(t));
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => void loadRun(tag), [tag, loadRun]);

  const winner = run?.verdict.winner;
  const base = useMemo(() => run?.variants.find((v) => v.key === "builtin"), [run]);

  return (
    <main className="mx-auto max-w-[1280px] space-y-4 p-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Scale className="size-5" /> Voice engines compared</CardTitle>
          <CardDescription>
            The same recorded calls played into three set-ups. All three use Sarvam&apos;s realtime STT and WebSocket TTS and the
            same brain, so only turn-taking differs: the built-in engine (Silero + our rules), Pipecat with Smart Turn v3, and
            Pipecat with Sarvam&apos;s own VAD. Times are measured on the caller&apos;s side, the same way for all three. Run the
            test with <code className="text-xs">docker compose --profile test run --rm voicetest</code>.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2">
          <Select value={tag} onValueChange={setTag} disabled={!runs?.length}>
            <SelectTrigger className="w-full min-w-0 sm:w-80"><SelectValue placeholder="No runs yet" /></SelectTrigger>
            <SelectContent>
              {(runs ?? []).map((r) => (
                <SelectItem key={r.tag} value={r.tag}>{r.tag} · {r.calls} calls{r.note ? ` · ${r.note.slice(0, 40)}` : ""}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => { void loadRuns(); void loadRun(tag); }}>
            <RefreshCw className="size-4" /> Refresh
          </Button>
          {error && <p className="w-full text-sm text-destructive">{error}</p>}
          {runs && runs.length === 0 && (
            <p className="w-full text-sm text-muted-foreground">No runs yet. Results appear here as soon as the first call of a run finishes.</p>
          )}
          {run?.meta.note && <p className="w-full break-words text-sm text-warning">{run.meta.note}</p>}
          {run && <div className="w-full"><Setup run={run} /></div>}
        </CardContent>
      </Card>

      {tag && !run && !error && <Skeleton className="h-56 w-full" />}

      {run && (
        <>
          <div className="grid gap-3 md:grid-cols-3">
            {run.variants.map((v) => <Kpi key={v.key} v={v} winner={v.key === winner} base={base} />)}
          </div>

          <Verdict run={run} />

          <div className="grid gap-3 lg:grid-cols-2">
            <Card className="min-w-0">
              <CardHeader className="pb-2">
                <CardTitle className="text-base">Where the time goes</CardTitle>
                <CardDescription>From the caller stopping to the first word they hear.</CardDescription>
              </CardHeader>
              <CardContent><StageBars variants={run.variants} /></CardContent>
            </Card>
            <Card className="min-w-0">
              <CardHeader className="pb-2">
                <CardTitle className="text-base">Every turn</CardTitle>
                <CardDescription>The spread matters as much as the middle: a few slow turns are what callers remember.</CardDescription>
              </CardHeader>
              <CardContent><Spread run={run} /></CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">All measures</CardTitle>
              <CardDescription>Green with a tick is the best on that row; grey numbers in brackets are the difference from the built-in engine.</CardDescription>
            </CardHeader>
            <CardContent><Compare run={run} /></CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-base">Calls</CardTitle>
              <CardDescription>Voice-to-voice P50 per call; the fastest is green. Problems: failed calls, wrong intents, talking over the caller, wrong decisions on a cut-in.</CardDescription>
            </CardHeader>
            <CardContent><Calls run={run} /></CardContent>
          </Card>
        </>
      )}
    </main>
  );
}
