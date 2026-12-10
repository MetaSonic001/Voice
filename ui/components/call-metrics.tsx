"use client";

// One call's speed and cost: how fast the caller heard each reply, which stage took the time, tokens, interruptions,
// tool (bank) calls and fallbacks. Computed by the brain from the stored turns (services/call_metrics.py).
import { fmtMs } from "@/components/labels";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { CallMetrics, Stats } from "@/lib/api";
import { cn } from "@/lib/utils";

const SHORT: Record<string, string> = {
  endpoint_ms: "End of speech", stt_ms: "STT", pii_ms: "PII model", understand_ms: "Understanding", search_ms: "Search",
  bank_ms: "Bank", llm_ttft_ms: "Answer 1st token", voice_out_ms: "Voice out*",
};
const ORDER = Object.keys(SHORT);
const stat = (s: Stats) => (s ? `${fmtMs(s.p50)} · ${fmtMs(s.p90)} · ${fmtMs(s.max)}` : "-");
const num = (n: number) => n.toLocaleString("en-IN");

function Tile({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: "good" | "bad" }) {
  return (
    <div className="min-w-0 rounded-lg border bg-background p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className={cn("mt-0.5 text-lg font-semibold tabular-nums", tone === "good" && "text-success", tone === "bad" && "text-destructive")}>{value}</p>
      {hint && <p className="text-[11px] text-muted-foreground">{hint}</p>}
    </div>
  );
}

export function CallMetricsPanel({ metrics, questions }: { metrics?: CallMetrics; questions: Record<string, string> }) {
  if (!metrics || metrics.summary.replies === 0) {
    return <Card className="py-4"><CardContent className="text-sm text-muted-foreground">No replies in this call yet.</CardContent></Card>;
  }
  const s = metrics.summary;
  const share = Object.entries(s.time_share_pct).sort((a, b) => b[1] - a[1]);
  const t = s.tokens;
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-2 gap-2 md:grid-cols-3 xl:grid-cols-6">
        <Tile label="Time to first audio (p50)" value={fmtMs(s.first_audio?.p50)} hint={s.first_audio ? `p90 ${fmtMs(s.first_audio.p90)} · max ${fmtMs(s.first_audio.max)}` : "spoken turns only"}
              tone={s.first_audio ? (s.first_audio.p50 < s.target_ms ? "good" : "bad") : undefined} />
        <Tile label={`Under ${fmtMs(s.target_ms)}`} value={s.first_audio_under_target_pct == null ? "-" : `${s.first_audio_under_target_pct}%`} hint="of spoken replies" />
        <Tile label="Brain: first sentence (p50)" value={fmtMs(s.first_reply?.p50)} hint={`turn start → first sentence ready${s.early_understanding ? ` · ${s.early_understanding} read early` : ""}`} />
        <Tile label="Answer LLM first token (p50)" value={fmtMs(s.answer_first_token?.p50)} hint="knowledge answers only" />
        <Tile label="Interruptions" value={s.interruption_rate_pct == null ? "-" : `${s.interruption_rate_pct}%`} hint={`${s.interruptions} in ${s.replies} replies`} />
        <Tile label="Cost (estimate)" value={`₹${s.cost.inr.toFixed(2)}`} hint={s.cost.prices_not_set.length ? `prices not set: ${s.cost.prices_not_set.join(", ")}` : "LLM + speech"} />
      </div>

      <Card className="gap-3 py-4">
        <CardHeader>
          <CardTitle className="text-sm">Where the time went</CardTitle>
          <CardDescription>Share of the measured time in this call, by stage. p50 · p90 · max per stage.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-1.5">
          {share.map(([k, pct]) => (
            <div key={k} className="grid grid-cols-[minmax(0,10rem)_1fr_auto] items-center gap-2 text-xs sm:grid-cols-[14rem_1fr_auto]">
              <span className="truncate" title={metrics.labels[k]}>{metrics.labels[k] ?? k}</span>
              <span className="h-2 overflow-hidden rounded-full bg-muted"><span className="block h-full rounded-full bg-primary" style={{ width: `${pct}%` }} /></span>
              <span className="tabular-nums text-muted-foreground">{pct}% · {stat(s.stages[k])}</span>
            </div>
          ))}
          <p className="pt-1 text-[11px] text-muted-foreground">
            * Voice out (text-to-speech first audio and the audio path) is what remains of the time to first audio after the measured stages: an estimate.
          </p>
        </CardContent>
      </Card>

      <Card className="gap-3 py-4">
        <CardHeader>
          <CardTitle className="text-sm">Per reply</CardTitle>
          <CardDescription>The slowest stage of each reply is highlighted.</CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto px-2 sm:px-6">
          <Table className="text-xs">
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead className="min-w-40">Caller said</TableHead>
                <TableHead>First audio</TableHead>
                <TableHead>First sentence</TableHead>
                {ORDER.map((k) => <TableHead key={k} className="whitespace-nowrap">{SHORT[k]}</TableHead>)}
                <TableHead>Tokens in / out</TableHead>
                <TableHead>Notes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {metrics.turns.map((m, i) => {
                const tok = Object.values(m.tokens);
                const tin = tok.reduce((a, x) => a + x.prompt_tokens, 0), tout = tok.reduce((a, x) => a + x.completion_tokens, 0);
                return (
                  <TableRow key={m.id}>
                    <TableCell className="tabular-nums">{i + 1}</TableCell>
                    <TableCell className="max-w-56 truncate" title={questions[m.id]}>{questions[m.id] ?? ""}</TableCell>
                    <TableCell className={cn("tabular-nums", m.first_audio_ms != null && m.first_audio_ms >= metrics.summary.target_ms && "text-destructive")}>{fmtMs(m.first_audio_ms)}</TableCell>
                    <TableCell className="tabular-nums">{fmtMs(m.first_reply_ms)}</TableCell>
                    {ORDER.map((k) => (
                      <TableCell key={k} className={cn("tabular-nums", m.slowest === k && "font-semibold text-warning")}>{k in m.stages ? fmtMs(m.stages[k]) : ""}</TableCell>
                    ))}
                    <TableCell className="whitespace-nowrap tabular-nums">{tin || tout ? `${num(tin)} / ${num(tout)}` : ""}</TableCell>
                    <TableCell className="space-x-1 whitespace-nowrap">
                      {m.early_understanding && <Badge variant="secondary" title="Understood while the caller paused (same input, same prompt)">read early</Badge>}
                      {m.tool_calls > 0 && <Badge variant="outline">{m.tool_calls} bank call{m.tool_calls > 1 ? "s" : ""}</Badge>}
                      {m.fallbacks.map((f) => <Badge key={f} variant="outline" className="border-warning/40 text-warning">{f}</Badge>)}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </CardContent>
      </Card>

      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <Tile label="Tokens in / out" value={`${num(t.prompt_tokens)} / ${num(t.completion_tokens)}`}
              hint={t.prompt_tokens ? `${Math.round((100 * t.cache_read_tokens) / t.prompt_tokens)}% of input from cache` : undefined} />
        <Tile label="Tool (bank) calls" value={String(s.tool_calls)} hint={s.tool_latency ? `p50 ${fmtMs(s.tool_latency.p50)} · max ${fmtMs(s.tool_latency.max)}` : undefined} />
        <Tile label="Fallbacks used" value={String(s.fallbacks)} hint="backup model or repaired output" tone={s.fallbacks ? "bad" : undefined} />
        <Tile label="System errors" value={String(s.errors)} tone={s.errors ? "bad" : undefined} />
      </div>
    </div>
  );
}
