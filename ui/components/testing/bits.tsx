"use client";

// Small shared parts of the Testing page. Colour carries meaning only: green passed, red failed or error, amber
// running / skipped / not cached, grey cancelled or queued. Every colour also has a word or an icon next to it.
import { CircleCheck, CircleDashed, CircleSlash, CircleX, LoaderCircle, TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { TsRun, TsSuite } from "@/lib/api";
import { cn } from "@/lib/utils";

export const STATUS_TEXT: Record<string, string> = {
  passed: "Passed", failed: "Failed", error: "Error", cancelled: "Stopped", queued: "Queued", running: "Running",
  skipped: "Nothing judged",
};

const STATUS_STYLE: Record<string, string> = {
  passed: "border-success/40 bg-success/10 text-success",
  failed: "border-destructive/40 bg-destructive/10 text-destructive",
  error: "border-destructive/40 bg-destructive/10 text-destructive",
  running: "border-warning/40 bg-warning/10 text-warning",
  skipped: "border-warning/40 bg-warning/10 text-warning",
  queued: "border-border bg-muted text-muted-foreground",
  cancelled: "border-border bg-muted text-muted-foreground",
};

export function StatusIcon({ status, className }: { status: string; className?: string }) {
  const c = cn("size-4 shrink-0", className);
  if (status === "passed") return <CircleCheck className={cn(c, "text-success")} aria-label="passed" />;
  if (status === "failed") return <CircleX className={cn(c, "text-destructive")} aria-label="failed" />;
  if (status === "error") return <TriangleAlert className={cn(c, "text-destructive")} aria-label="error" />;
  if (status === "running") return <LoaderCircle className={cn(c, "animate-spin text-warning")} aria-label="running" />;
  if (status === "skipped") return <CircleSlash className={cn(c, "text-warning")} aria-label="skipped" />;
  return <CircleDashed className={cn(c, "text-muted-foreground")} aria-label={status} />;
}

export function StatusBadge({ status, className }: { status: string; className?: string }) {
  return (
    <Badge variant="outline" className={cn("gap-1 font-medium", STATUS_STYLE[status], className)}>
      <StatusIcon status={status} className="size-3" /> {STATUS_TEXT[status] ?? status}
    </Badge>
  );
}

export function CostBadge({ cost }: { cost: TsSuite["cost"] }) {
  const text = { free: "Free", replay: "Replay (free) · live costs", live: "Paid: Bedrock + Sarvam" }[cost];
  return (
    <Badge variant="outline" className={cn("font-normal", cost === "live" ? "border-warning/50 text-warning" : "text-muted-foreground")}>
      {text}
    </Badge>
  );
}

/** The last runs of a suite (or of one test) as small squares, oldest left: the trend at a glance. */
export function HistoryStrip({ statuses, titles, max = 12 }: { statuses: string[]; titles?: string[]; max?: number }) {
  const shown = statuses.slice(0, max).reverse();
  const tips = (titles ?? []).slice(0, max).reverse();
  if (!shown.length) return <span className="text-xs text-muted-foreground">no runs yet</span>;
  return (
    <span className="inline-flex items-center gap-0.5" aria-label={`last ${shown.length} runs: ${shown.join(", ")}`}>
      {shown.map((s, i) => (
        <span key={i} title={tips[i] ?? s}
              className={cn("inline-block h-3.5 w-2 rounded-[2px]",
                            s === "passed" ? "bg-success" : s === "failed" || s === "error" ? "bg-destructive"
                              : s === "running" || s === "skipped" ? "bg-warning" : "bg-muted-foreground/30")} />
      ))}
    </span>
  );
}

/** A flaky test: both a pass and a fail on the same commit. */
export function isFlaky(h: { status: string; commit?: string }[]) {
  const by: Record<string, Set<string>> = {};
  for (const x of h) if (x.commit) (by[x.commit] ??= new Set()).add(x.status === "error" ? "failed" : x.status);
  return Object.values(by).some((s) => s.has("passed") && s.has("failed"));
}

export function Progress({ run }: { run: TsRun }) {
  const p = run.progress;
  if (!p) return null;
  const pct = p.total ? Math.min(100, Math.round((100 * p.done) / p.total)) : null;
  return (
    <div className="space-y-1">
      <div className="h-2 w-full overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={pct ?? undefined}
           aria-valuemin={0} aria-valuemax={100}>
        <div className={cn("h-full rounded-full bg-warning transition-all", pct === null && "w-1/3 animate-pulse")}
             style={pct !== null ? { width: `${pct}%` } : undefined} />
      </div>
      <p className="truncate text-xs text-muted-foreground" title={p.current}>
        {p.total ? `${p.done} of ${p.total}` : p.done ? `${p.done} done` : ""}{p.current ? ` · ${p.current}` : ""}
      </p>
    </div>
  );
}

export const when = (iso?: string | null) => {
  if (!iso) return "";
  const d = new Date(iso.length <= 19 ? `${iso}` : iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
};

export const ago = (iso?: string | null) => {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (Number.isNaN(s)) return "";
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
};

export const secs = (s?: number | null) =>
  s === null || s === undefined ? "" : s < 90 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;

/** The run's headline: pass count, plus the suite's key number when it has one. */
export function headline(run: TsRun): string {
  const s = run.summary ?? {};
  const m = (run.metrics ?? {}) as Record<string, unknown>;
  const parts: string[] = [];
  if (s.total) parts.push(`${s.passed ?? 0}/${s.total} passed`);
  if (s.skipped) parts.push(`${s.skipped} not run`);
  for (const [k, label] of [["pass_rate", "pass rate"], ["mrr", "MRR"], ["calls_per_vcpu_estimate", "calls / vCPU"],
                            ["end_of_turn_ms_p50", "end of turn P50 ms"], ["winner", "best"]] as const) {
    if (m[k] !== undefined && m[k] !== null) parts.push(`${label} ${typeof m[k] === "number" && k === "pass_rate" ? `${m[k]}%` : m[k]}`);
  }
  return parts.join(" · ");
}

export function fmtValue(v: unknown): string {
  if (v === null || v === undefined || v === "") return "-";
  if (typeof v === "number") return Number.isInteger(v) ? v.toLocaleString() : (Math.round(v * 100) / 100).toLocaleString();
  if (typeof v === "boolean") return v ? "yes" : "no";
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

export const METRIC_LABELS: Record<string, string> = {
  pass_rate: "Pass rate %", judged: "Items judged", not_cached: "Not run (not in the replay cache)", turn_ms_p50: "Turn P50 ms",
  turn_ms_p95: "Turn P95 ms", understand_ms_p50: "Understanding P50 ms", understand_ms_p95: "Understanding P95 ms",
  outcome_accuracy: "Right outcome %", fact_accuracy: "Right figures %", "hit@1": "Search hit@1 %", "hit@3": "Search hit@3 %",
  "hit@5": "Search hit@5 %", "hit@6": "Search hit@6 %", mrr: "Search MRR", "hit@k_before_rerank": "hit@k before rerank %",
  search_ms_p50: "Search P50 ms", search_ms_p95: "Search P95 ms", questions: "Questions", reranker: "Reranker", embedder: "Embedder",
  cpu_ms_per_turn: "CPU ms per turn", calls_per_vcpu_estimate: "Calls one vCPU can carry (estimate)",
  latency_knee_callers: "Latency doubles at (callers)", llm_stand_in_ms: "Stand-in LLM delay ms", machine_cpus: "CPUs on this machine",
  end_of_turn_ms_p50: "End of turn P50 ms", end_of_turn_ms_p90: "End of turn P90 ms", end_of_turn_ms_mean: "End of turn mean ms",
  stop_ms_p50: "Time to stop P50 ms", stop_ms_p90: "Time to stop P90 ms", scenarios: "Scenarios", ok: "As expected",
  engine: "Engine", minutes: "Minutes", setup_id: "Set-up id", exit_code: "Exit code", winner: "Best set-up",
  turns_measured: "Turns measured", eval_run: "Eval run id", assumption: "Assumption",
};
