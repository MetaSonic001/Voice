"use client";

// Two runs of one suite side by side: what broke (passed before, fails now) first, then what was fixed, then the
// numbers with their change. The way to check "nothing got worse" after a change.
import { ArrowRight } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { METRIC_LABELS, StatusIcon, fmtValue, when } from "@/components/testing/bits";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { testing, type TsInfo, type TsRun, type TsRunFull } from "@/lib/api";
import { cn } from "@/lib/utils";

// Numbers where a lower value is better; all others: higher is better.
const LOWER = /(_ms|ms_|errors|not_cached|lag|cpu|rss|seconds|minutes|knee)/;

type Row = { id: string; name: string; a?: string; b?: string; kind: "broke" | "fixed" | "new" | "gone" | "same-fail" | "same" };

export function Compare({ info, runs }: { info: TsInfo | null; runs: TsRun[] }) {
  const done = runs.filter((r) => !r.legacy && ["passed", "failed", "error"].includes(r.status));
  const suites = (info?.suites ?? []).filter((s) => done.some((r) => r.suite === s.id));
  const [suite, setSuite] = useState("");
  const [aId, setA] = useState("");
  const [bId, setB] = useState("");
  const [a, setRunA] = useState<TsRunFull | null>(null);
  const [b, setRunB] = useState<TsRunFull | null>(null);
  const list = done.filter((r) => r.suite === suite);

  useEffect(() => {
    if (!suite && suites[0]) setSuite(suites[0].id);
  }, [suite, suites]);
  useEffect(() => {
    setB(list[0]?.id ?? "");
    setA(list[1]?.id ?? "");
  }, [suite]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setRunA(null); if (aId) void testing.run(aId).then(setRunA); }, [aId]);
  useEffect(() => { setRunB(null); if (bId) void testing.run(bId).then(setRunB); }, [bId]);

  const rows = useMemo<Row[]>(() => {
    if (!a || !b) return [];
    const ma = new Map(a.items.map((i) => [i.id, i]));
    const mb = new Map(b.items.map((i) => [i.id, i]));
    const ids = [...new Set([...ma.keys(), ...mb.keys()])];
    const bad = (s?: string) => s === "failed" || s === "error";
    return ids.map((id) => {
      const x = ma.get(id), y = mb.get(id);
      const kind: Row["kind"] = !x ? "new" : !y ? "gone" : x.status === "passed" && bad(y.status) ? "broke"
        : bad(x.status) && y.status === "passed" ? "fixed" : bad(y.status) ? "same-fail" : "same";
      return { id, name: (y ?? x)!.name, a: x?.status, b: y?.status, kind };
    }).sort((p, q) => ["broke", "same-fail", "fixed", "new", "gone", "same"].indexOf(p.kind) - ["broke", "same-fail", "fixed", "new", "gone", "same"].indexOf(q.kind));
  }, [a, b]);

  const metrics = useMemo(() => {
    if (!a || !b) return [];
    const ma = (a.metrics ?? {}) as Record<string, unknown>, mb = (b.metrics ?? {}) as Record<string, unknown>;
    return [...new Set([...Object.keys(ma), ...Object.keys(mb)])]
      .filter((k) => typeof ma[k] === "number" || typeof mb[k] === "number")
      .map((k) => {
        const x = ma[k] as number | undefined, y = mb[k] as number | undefined;
        const d = typeof x === "number" && typeof y === "number" ? y - x : null;
        const better = d === null || d === 0 ? null : LOWER.test(k) ? d < 0 : d > 0;
        return { k, x, y, d, better };
      });
  }, [a, b]);

  const count = (k: Row["kind"]) => rows.filter((r) => r.kind === k).length;
  const pick = (value: string, set: (v: string) => void, label: string) => (
    <div className="min-w-0 flex-1 space-y-1.5">
      <Label>{label}</Label>
      <Select value={value} onValueChange={set}>
        <SelectTrigger className="w-full"><SelectValue placeholder="Pick a run" /></SelectTrigger>
        <SelectContent>
          {list.map((r) => <SelectItem key={r.id} value={r.id}>{when(r.created)} · {r.summary?.passed ?? 0}/{r.summary?.total ?? 0}{r.git?.commit ? ` · ${r.git.commit}` : ""}</SelectItem>)}
        </SelectContent>
      </Select>
    </div>
  );

  if (!suites.length) return <p className="text-sm text-muted-foreground">Compare needs two finished runs of the same suite.</p>;
  return (
    <div className="space-y-4">
      <Card>
        <CardContent className="flex flex-col gap-3 pt-6 sm:flex-row sm:items-end">
          <div className="space-y-1.5 sm:w-56">
            <Label>Suite</Label>
            <Select value={suite} onValueChange={setSuite}>
              <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{suites.map((s) => <SelectItem key={s.id} value={s.id}>{s.title}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          {pick(aId, setA, "Before (baseline)")}
          <ArrowRight className="hidden size-4 shrink-0 self-center text-muted-foreground sm:block" />
          {pick(bId, setB, "After")}
        </CardContent>
      </Card>
      {list.length < 2 && <p className="text-sm text-muted-foreground">This suite has only one finished run so far.</p>}
      {aId && bId && (!a || !b) && <Skeleton className="h-48 w-full" />}
      {a && b && (
        <>
          <div className="flex flex-wrap gap-2">
            <Badge variant="outline" className={cn(count("broke") ? "border-destructive/50 text-destructive" : "text-success")}>{count("broke")} broke</Badge>
            <Badge variant="outline" className="text-success">{count("fixed")} fixed</Badge>
            <Badge variant="outline">{count("same-fail")} still failing</Badge>
            <Badge variant="outline" className="text-muted-foreground">{count("new")} new · {count("gone")} gone · {count("same")} unchanged</Badge>
          </div>
          {metrics.length > 0 && (
            <Card>
              <CardHeader className="pb-2"><CardTitle className="text-base">Numbers</CardTitle>
                <CardDescription>Green: better after the change. Red: worse.</CardDescription></CardHeader>
              <CardContent className="overflow-x-auto">
                <table className="w-full min-w-[480px] text-sm">
                  <thead><tr className="text-left text-xs text-muted-foreground"><th className="p-1.5 font-medium">Measure</th><th className="p-1.5 font-medium">Before</th><th className="p-1.5 font-medium">After</th><th className="p-1.5 font-medium">Change</th></tr></thead>
                  <tbody>
                    {metrics.map((m) => (
                      <tr key={m.k} className="border-t tabular-nums">
                        <td className="p-1.5">{METRIC_LABELS[m.k] ?? m.k}</td>
                        <td className="p-1.5">{fmtValue(m.x)}</td><td className="p-1.5">{fmtValue(m.y)}</td>
                        <td className={cn("p-1.5", m.better === true && "text-success", m.better === false && "text-destructive")}>
                          {m.d === null ? "-" : `${m.d > 0 ? "+" : ""}${fmtValue(m.d)}`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </CardContent>
            </Card>
          )}
          <Card>
            <CardHeader className="pb-2"><CardTitle className="text-base">Every test</CardTitle>
              <CardDescription>What broke comes first.</CardDescription></CardHeader>
            <CardContent>
              <ul className="divide-y rounded-md border">
                {rows.filter((r) => r.kind !== "same").map((r) => (
                  <li key={r.id} className="flex min-w-0 items-center gap-2 p-2 text-sm">
                    <span className="flex shrink-0 items-center gap-1">{r.a ? <StatusIcon status={r.a} /> : <span className="size-4" />}<ArrowRight className="size-3 text-muted-foreground" />{r.b ? <StatusIcon status={r.b} /> : <span className="size-4" />}</span>
                    <span className="min-w-0 flex-1 break-words">{r.name}</span>
                    <Badge variant="outline" className={cn("shrink-0", r.kind === "broke" && "border-destructive/50 text-destructive", r.kind === "fixed" && "text-success")}>{r.kind.replace("-", " ")}</Badge>
                  </li>
                ))}
                {!rows.some((r) => r.kind !== "same") && <li className="p-2 text-sm text-muted-foreground">No test changed: every result is the same.</li>}
              </ul>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
