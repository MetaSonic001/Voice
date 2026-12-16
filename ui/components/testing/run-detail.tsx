"use client";

// One run: status and live progress, the gates it must meet, its numbers, every result (filterable, failures first,
// each with its history across runs), the voice engine view for engine-test runs, and the log.
import { ArrowLeft, ChevronDown, ChevronRight, Copy, RefreshCw, Square } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";

import { EngineView } from "@/components/testing/engine-view";
import {
  HistoryStrip, METRIC_LABELS, Progress, StatusBadge, StatusIcon, ago, fmtValue, isFlaky, secs, when,
} from "@/components/testing/bits";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { testing, type TsHistory, type TsItem, type TsRunFull } from "@/lib/api";
import { cn } from "@/lib/utils";

const LIVE = new Set(["queued", "running"]);
const ORDER: Record<string, number> = { failed: 0, error: 0, skipped: 1, passed: 2 };

function Details({ details }: { details: Record<string, unknown> }) {
  const steps = details.steps as Record<string, unknown>[] | undefined;
  const stages = details.stages as Record<string, number | null> | undefined;
  const rest = Object.entries(details).filter(([k]) => !["steps", "stages"].includes(k));
  return (
    <div className="space-y-3">
      {steps && steps.length > 0 && (
        <ol className="space-y-2">
          {steps.map((s, i) => (
            <li key={i} className={cn("rounded-md border p-2 text-sm", s.ok === false && "border-destructive/50")}>
              <p className="break-words"><span className="text-muted-foreground">Caller:</span> {String(s.say ?? "")}</p>
              <p className="mt-1 break-words"><span className="text-muted-foreground">Agent ({String(s.outcome ?? "")}):</span> {String(s.answer ?? "")}</p>
              <div className="mt-1 flex flex-wrap gap-1">
                {Object.entries((s.checks as Record<string, boolean>) ?? {}).map(([k, ok]) => (
                  <Badge key={k} variant="outline" className={ok ? "text-success" : "border-destructive/50 text-destructive"}>
                    {ok ? "✓" : "✗"} {k}
                  </Badge>
                ))}
                {s.total_ms != null && <Badge variant="outline" className="text-muted-foreground">{String(s.total_ms)} ms</Badge>}
                {Array.isArray(s.requests) && s.requests.length > 0 && (
                  <Badge variant="outline" className="max-w-full truncate text-muted-foreground">{(s.requests as string[]).join(" · ")}</Badge>
                )}
              </div>
            </li>
          ))}
        </ol>
      )}
      {stages && <StageBar stages={stages} />}
      {rest.length > 0 && (
        <dl className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
          {rest.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="truncate text-muted-foreground">{k.replaceAll("_", " ")}</dt>
              <dd className="min-w-0 break-words font-mono text-xs leading-5">{fmtValue(v)}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

/** Stage times of one turn on one scale (search, LLM...). Stages overlap in time, so the bars are not added up. */
function StageBar({ stages }: { stages: Record<string, number | null> }) {
  const rows = Object.entries(stages).filter(([, v]) => typeof v === "number") as [string, number][];
  if (!rows.length) return null;
  const max = Math.max(...rows.map(([, v]) => v), 1);
  return (
    <div className="space-y-1" aria-label="time per stage">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[7rem_minmax(0,1fr)_4.5rem] items-center gap-2 text-xs">
          <span className="truncate text-muted-foreground">{k.replace("_ms", "").replaceAll("_", " ")}</span>
          <span className="h-2 rounded-full bg-muted"><span className="block h-2 rounded-full bg-primary/70" style={{ width: `${(100 * v) / max}%` }} /></span>
          <span className="text-right tabular-nums">{Math.round(v)} ms</span>
        </div>
      ))}
    </div>
  );
}

function ItemRow({ item, suite, open, onToggle }: { item: TsItem; suite: string; open: boolean; onToggle: () => void }) {
  const [hist, setHist] = useState<TsHistory | null>(null);
  useEffect(() => {
    if (open && !hist) testing.history(suite, item.id).then(setHist).catch(() => setHist([]));
  }, [open, hist, suite, item.id]);
  return (
    <li className="border-b last:border-0">
      <button type="button" onClick={onToggle} aria-expanded={open}
              className="flex w-full min-w-0 items-start gap-2 px-2 py-2 text-left text-sm hover:bg-accent/40">
        {open ? <ChevronDown className="mt-0.5 size-4 shrink-0" /> : <ChevronRight className="mt-0.5 size-4 shrink-0" />}
        <StatusIcon status={item.status} className="mt-0.5" />
        <span className="min-w-0 flex-1">
          <span className="block break-words">{item.name}</span>
          {item.message && !open && <span className="block truncate text-xs text-muted-foreground">{item.message.split("\n")[0]}</span>}
        </span>
        {item.duration_ms != null && <span className="shrink-0 text-xs tabular-nums text-muted-foreground">{item.duration_ms < 1000 ? `${Math.round(item.duration_ms)} ms` : secs(item.duration_ms / 1000)}</span>}
      </button>
      {open && (
        <div className="space-y-3 px-2 pb-3 pl-10">
          <p className="break-all font-mono text-xs text-muted-foreground">{item.id}</p>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-muted-foreground">Last runs:</span>
            {hist ? <HistoryStrip statuses={hist.map((h) => h.status)} titles={hist.map((h) => `${h.run} · ${h.status}`)} /> : <Skeleton className="h-3.5 w-24" />}
            {hist && isFlaky(hist) && <Badge variant="outline" className="border-warning/50 text-warning">flaky: passed and failed on one commit</Badge>}
          </div>
          {item.message && (
            <pre className="max-h-72 overflow-auto rounded-md bg-muted p-2 text-xs leading-5 whitespace-pre-wrap break-words">{item.message}</pre>
          )}
          {item.details && <Details details={item.details} />}
        </div>
      )}
    </li>
  );
}

function Results({ run }: { run: TsRunFull }) {
  const [filter, setFilter] = useState<string>("problems");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const counts = useMemo(() => {
    const c: Record<string, number> = { all: run.items.length, problems: 0, passed: 0, skipped: 0 };
    for (const i of run.items) {
      if (i.status === "failed" || i.status === "error") c.problems++;
      else c[i.status] = (c[i.status] ?? 0) + 1;
    }
    return c;
  }, [run.items]);
  useEffect(() => { if (counts.problems === 0) setFilter("all"); }, [counts.problems]);
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return run.items
      .filter((i) => filter === "all" || (filter === "problems" ? i.status === "failed" || i.status === "error" : i.status === filter))
      .filter((i) => !needle || `${i.id} ${i.name} ${i.group} ${i.message}`.toLowerCase().includes(needle))
      .sort((a, b) => (ORDER[a.status] ?? 3) - (ORDER[b.status] ?? 3));
  }, [run.items, filter, q]);
  const groups = useMemo(() => {
    const g = new Map<string, TsItem[]>();
    for (const i of shown) g.set(i.group || "", [...(g.get(i.group || "") ?? []), i]);
    return [...g.entries()];
  }, [shown]);
  if (!run.items.length) return <p className="text-sm text-muted-foreground">No results yet.</p>;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {(["problems", "all", "passed", "skipped"] as const).map((f) => (
          <Button key={f} size="sm" variant={filter === f ? "secondary" : "ghost"} onClick={() => setFilter(f)}
                  disabled={!counts[f]} aria-pressed={filter === f}>
            {f === "problems" ? "Failed" : f === "skipped" ? "Not run" : f[0].toUpperCase() + f.slice(1)} ({counts[f] ?? 0})
          </Button>
        ))}
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search results" className="h-8 w-full sm:ml-auto sm:w-64" />
      </div>
      {groups.map(([g, items]) => (
        <div key={g} className="min-w-0">
          {g && (
            <p className="mb-1 flex items-center gap-2 text-xs font-medium text-muted-foreground">
              <span className="truncate">{g}</span>
              <span className="tabular-nums">{items.filter((i) => i.status === "passed").length}/{items.length}</span>
            </p>
          )}
          <ul className="rounded-md border">
            {items.map((i) => (
              <ItemRow key={i.id} item={i} suite={run.suite} open={open.has(i.id)}
                       onToggle={() => setOpen((s) => { const n = new Set(s); if (n.has(i.id)) n.delete(i.id); else n.add(i.id); return n; })} />
            ))}
          </ul>
        </div>
      ))}
      {!shown.length && <p className="text-sm text-muted-foreground">Nothing matches.</p>}
    </div>
  );
}

function Log({ id, live }: { id: string; live: boolean }) {
  const [text, setText] = useState<string | null>(null);
  const ref = useRef<HTMLPreElement>(null);
  const load = useCallback(() => testing.log(id).then(setText).catch(() => setText("")), [id]);
  useEffect(() => {
    void load();
    if (!live) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [load, live]);
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight; }, [text]);
  if (text === null) return <Skeleton className="h-40 w-full" />;
  return (
    <pre ref={ref} className="max-h-[32rem] overflow-auto rounded-md bg-muted p-3 font-mono text-xs leading-5 whitespace-pre-wrap break-words">
      {text || "Nothing printed yet."}
    </pre>
  );
}

function Numbers({ run }: { run: TsRunFull }) {
  const m = (run.metrics ?? {}) as Record<string, unknown>;
  const flat = Object.entries(m).filter(([, v]) => v === null || typeof v !== "object");
  const steps = Array.isArray(m.steps) ? (m.steps as Record<string, number>[]) : null;
  const byClass = m.by_class as Record<string, { ok: number; n: number }> | undefined;
  const byGroup = m.by_group as Record<string, { ok: number; n: number; name: string }> | undefined;
  const variants = m.variants as Record<string, Record<string, unknown>> | undefined;
  return (
    <div className="space-y-4">
      {flat.length > 0 && (
        <dl className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          {flat.map(([k, v]) => (
            <div key={k} className="min-w-0 rounded-md border p-2">
              <dt className="truncate text-xs text-muted-foreground" title={k}>{METRIC_LABELS[k] ?? k.replaceAll("_", " ")}</dt>
              <dd className="truncate text-lg font-semibold tabular-nums" title={fmtValue(v)}>{fmtValue(v)}</dd>
            </div>
          ))}
        </dl>
      )}
      {(byClass || byGroup) && (
        <div className="space-y-1">
          <p className="text-sm font-medium">{byClass ? "By failure class" : "By scenario group"}</p>
          {Object.entries(byClass ?? byGroup ?? {}).map(([k, v]) => (
            <div key={k} className="grid grid-cols-[minmax(0,14rem)_minmax(0,1fr)_3.5rem] items-center gap-2 text-sm">
              <span className="truncate" title={"name" in v ? `${k}. ${(v as { name: string }).name}` : k}>{"name" in v ? `${k}. ${(v as { name: string }).name}` : k}</span>
              <span className="h-2 rounded-full bg-destructive/25">
                <span className="block h-2 rounded-full bg-success" style={{ width: `${(100 * v.ok) / Math.max(1, v.n)}%` }} />
              </span>
              <span className="text-right tabular-nums">{v.ok}/{v.n}</span>
            </div>
          ))}
        </div>
      )}
      {steps && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead><tr className="text-left text-xs text-muted-foreground">
              {["Callers", "Turns", "Turns/s", "P50 ms", "P95 ms", "P99 ms", "Errors", "CPU %", "Loop lag P95 ms", "Memory MB"].map((h) => <th key={h} className="p-1.5 font-medium">{h}</th>)}
            </tr></thead>
            <tbody>
              {steps.map((s) => (
                <tr key={s.callers} className="border-t tabular-nums">
                  {[s.callers, s.turns, s.turns_per_s, s.p50_ms, s.p95_ms, s.p99_ms, s.errors, s.cpu_percent, s.loop_lag_p95_ms, s.rss_mb].map((v, i) => (
                    <td key={i} className={cn("p-1.5", i === 6 && v > 0 && "text-destructive", i === 8 && v > 100 && "text-destructive")}>{fmtValue(v)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {variants && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[560px] text-sm">
            <thead><tr className="text-left text-xs text-muted-foreground">
              {["Set-up", "V2V P50", "P90", "P99", "Stop P50", "Talk over", "Wrong stops", "Intent", "Code"].map((h) => <th key={h} className="p-1.5 font-medium">{h}</th>)}
            </tr></thead>
            <tbody>
              {Object.entries(variants).map(([k, v]) => (
                <tr key={k} className="border-t tabular-nums">
                  <td className="p-1.5">{String(v.label ?? k)}</td>
                  {["v2v_p50", "v2v_p90", "v2v_p99", "stop_p50", "talk_over", "false_stops", "intent_ok", "code_ok"].map((x) => (
                    <td key={x} className="p-1.5">{fmtValue(v[x] && typeof v[x] === "object" && "n" in (v[x] as object) ? `${(v[x] as { ok: number }).ok}/${(v[x] as { n: number }).n}` : v[x])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!flat.length && !steps && !variants && !byClass && !byGroup && <p className="text-sm text-muted-foreground">No numbers for this run.</p>}
    </div>
  );
}

export function RunDetail({ id, onBack, onRerun }: { id: string; onBack: () => void; onRerun?: (suite: string, params: Record<string, unknown>) => void }) {
  const [run, setRun] = useState<TsRunFull | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setRun(await testing.run(id));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);
  useEffect(() => { setRun(null); void load(); }, [load]);
  const live = !!run && LIVE.has(run.status);
  useEffect(() => {
    if (!live) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [live, load]);

  const stop = async () => {
    try {
      await testing.cancel(id);
      toast.success("Stopping the run");
      void load();
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  if (error) return (
    <Card><CardContent className="space-y-2 pt-6">
      <Button size="sm" variant="ghost" onClick={onBack}><ArrowLeft className="size-4" /> All runs</Button>
      <p className="text-sm text-destructive">{error}</p>
    </CardContent></Card>
  );
  if (!run) return <Skeleton className="h-72 w-full" />;
  const s = run.summary ?? {};
  const tag = run.links?.voicetest_tag;
  const cost = run.cost ?? {};
  const params = Object.entries(run.params ?? {}).filter(([, v]) => v !== "" && v !== null && v !== undefined);
  const cli = `python -m tests run ${run.suite}${params.map(([k, v]) => ` --set ${k}=${String(v).includes(" ") ? `"${v}"` : v}`).join("")}`;
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="ghost" className="-ml-2" onClick={onBack}><ArrowLeft className="size-4" /> All runs</Button>
            <div className="ml-auto flex flex-wrap gap-2">
              {live && !run.legacy && (
                <AlertDialog>
                  <AlertDialogTrigger asChild><Button size="sm" variant="outline"><Square className="size-4" /> Stop</Button></AlertDialogTrigger>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>Stop this run?</AlertDialogTitle>
                      <AlertDialogDescription>What finished so far is kept. A paid run stops making calls.</AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>Keep running</AlertDialogCancel>
                      <AlertDialogAction onClick={stop}>Stop the run</AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              )}
              {onRerun && !run.legacy && !live && (
                <Button size="sm" variant="outline" onClick={() => onRerun(run.suite, run.params ?? {})}><RefreshCw className="size-4" /> Run again</Button>
              )}
              <Button size="sm" variant="ghost" onClick={() => { void navigator.clipboard?.writeText(cli); toast.success("Command copied"); }}
                      title={cli}><Copy className="size-4" /> Command</Button>
            </div>
          </div>
          <CardTitle className="flex min-w-0 flex-wrap items-center gap-2 text-lg">
            <StatusBadge status={run.status} /> <span className="min-w-0 break-words">{run.title}</span>
          </CardTitle>
          <CardDescription className="flex flex-wrap gap-x-3 gap-y-1">
            <span className="font-mono text-xs">{run.id}</span>
            <span>{when(run.started ?? run.created)}{run.finished ? ` · took ${secs(s.seconds)}` : ""}</span>
            {run.git?.commit && <span>commit {run.git.commit}{run.git.dirty ? " + local changes" : ""}</span>}
            {run.trigger && <span>started from {run.trigger === "ui" ? "this page" : run.trigger === "voicetest" ? "the engine test" : "the command line"}</span>}
            {run.host && <span>on {run.host}</span>}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {live && <Progress run={run} />}
          {run.error && <pre className="max-h-48 overflow-auto rounded-md bg-destructive/10 p-2 text-xs whitespace-pre-wrap break-words text-destructive">{run.error}</pre>}
          <div className="flex flex-wrap gap-2 text-sm">
            {s.total != null && <Badge variant="outline" className="text-success">{s.passed ?? 0} passed</Badge>}
            {!!s.failed && <Badge variant="outline" className="border-destructive/50 text-destructive">{s.failed} failed</Badge>}
            {!!s.error && <Badge variant="outline" className="border-destructive/50 text-destructive">{s.error} errors</Badge>}
            {!!s.skipped && <Badge variant="outline" className="border-warning/50 text-warning">{s.skipped} not run</Badge>}
            {cost.mode !== undefined && (
              <Badge variant="outline" className={cn(cost.mode === "live" ? "border-warning/50 text-warning" : "text-muted-foreground")}>
                {cost.mode === "live" ? `live: ${fmtValue(cost.live_llm_calls)} real LLM calls${cost.cap ? ` (cap ${cost.cap})` : ""}` : cost.mode === "replay" ? `replay: ${fmtValue(cost.cache_hits)} from cache, 0 paid` : "free"}
                {cost.llm_cost ? ` · ≈ ${fmtValue(cost.llm_cost)}` : ""}
              </Badge>
            )}
            {params.map(([k, v]) => <Badge key={k} variant="secondary" className="max-w-full truncate font-normal">{k} = {String(v)}</Badge>)}
          </div>
          {(run.gates ?? []).length > 0 && (
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {run.gates!.map((g) => (
                <div key={g.name} className={cn("rounded-md border p-2", g.ok ? "border-success/40" : "border-destructive/50 bg-destructive/5")}>
                  <p className="flex items-center gap-1.5 text-sm font-medium"><StatusIcon status={g.ok ? "passed" : "failed"} /> {g.name}</p>
                  <p className="text-sm tabular-nums">{fmtValue(g.value)} <span className="text-muted-foreground">(needs {g.target})</span></p>
                  {g.note && <p className="text-xs text-muted-foreground">{g.note}</p>}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Tabs defaultValue={tag ? "engine" : "results"}>
        <TabsList className="w-full justify-start overflow-x-auto overflow-y-hidden sm:w-auto">
          {tag && <TabsTrigger value="engine">Engine view</TabsTrigger>}
          <TabsTrigger value="results">Results ({run.items.length})</TabsTrigger>
          <TabsTrigger value="numbers">Numbers</TabsTrigger>
          {!run.legacy && <TabsTrigger value="log">Log</TabsTrigger>}
        </TabsList>
        {tag && <TabsContent value="engine" className="mt-3"><EngineView tag={tag} /></TabsContent>}
        <TabsContent value="results" className="mt-3">
          <Card><CardContent className="pt-6">
            {run.legacy ? <p className="text-sm text-muted-foreground">This engine-test run is from before the Testing page: its calls are under Engine view.</p> : <Results run={run} />}
          </CardContent></Card>
        </TabsContent>
        <TabsContent value="numbers" className="mt-3"><Card><CardContent className="pt-6"><Numbers run={run} /></CardContent></Card></TabsContent>
        {!run.legacy && <TabsContent value="log" className="mt-3"><Log id={run.id} live={live} /></TabsContent>}
      </Tabs>
      <p className="text-xs text-muted-foreground">Updated {ago(run.finished ?? run.started)} · {live ? "refreshing every 2 s" : "final"}</p>
    </div>
  );
}
