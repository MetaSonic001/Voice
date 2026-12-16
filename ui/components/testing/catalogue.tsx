"use client";

// Every test there is, before running anything: a suite list on the left, the tests on the right, searchable, with
// what each one checks. A single test (or pack item) can be run on its own from here.
import { Play, RefreshCw, Search } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { CostBadge, ago } from "@/components/testing/bits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { testing, type TsCatalogue, type TsInfo, type TsTest } from "@/lib/api";
import { cn } from "@/lib/utils";

const LIMIT = 300;

/** What to pass to run just this one test. */
function only(suite: string, t: TsTest): Record<string, unknown> | null {
  if (["unit", "integration", "security", "resilience"].includes(suite)) {
    const fn = t.name.split("[")[0];
    return { match: fn };
  }
  if (suite === "conversation") {
    const pack = t.group.split(" · ")[0];
    return { pack, only: t.id };
  }
  if (suite === "golden") return { only: t.id };
  if (suite === "voice-engine") return { calls: t.id };
  return null;
}

export function Catalogue({ info, catalogue, onRun, onRefresh }: {
  info: TsInfo | null; catalogue: TsCatalogue | null; onRun: (suite: string, params: Record<string, unknown>) => void;
  onRefresh: () => void;
}) {
  const [suite, setSuite] = useState("all");
  const [q, setQ] = useState("");
  const suites = info?.suites ?? [];
  const rows = useMemo(() => {
    if (!catalogue) return [];
    const needle = q.trim().toLowerCase();
    const out: { suite: string; t: TsTest }[] = [];
    for (const [sid, s] of Object.entries(catalogue.suites)) {
      if (suite !== "all" && sid !== suite) continue;
      for (const t of s.tests) {
        if (needle && !`${t.id} ${t.name} ${t.group} ${t.doc ?? ""} ${t.file_doc ?? ""} ${(t.tags ?? []).join(" ")}`.toLowerCase().includes(needle)) continue;
        out.push({ suite: sid, t });
      }
    }
    return out;
  }, [catalogue, suite, q]);
  const total = Object.values(catalogue?.suites ?? {}).reduce((n, s) => n + s.count, 0);

  const refresh = async () => {
    try {
      await testing.refreshCatalogue();
      toast.success("Refreshing the list of tests (about a minute)");
      setTimeout(onRefresh, 60_000);
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  if (!catalogue) return <Skeleton className="h-72 w-full" />;
  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <Card className="h-fit min-w-0">
        <CardContent className="space-y-1 p-2">
          <nav aria-label="Suites" className="flex gap-1 overflow-x-auto lg:flex-col lg:overflow-visible">
            {[{ id: "all", title: "Every test", count: total }, ...suites.map((s) => ({ id: s.id, title: s.title, count: catalogue.suites[s.id]?.count ?? 0 }))].map((s) => (
              <button key={s.id} type="button" onClick={() => setSuite(s.id)} aria-pressed={suite === s.id}
                      className={cn("flex shrink-0 items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-sm whitespace-nowrap",
                                    suite === s.id ? "bg-secondary font-medium" : "hover:bg-accent/50")}>
                <span className="truncate">{s.title}</span><span className="tabular-nums text-xs text-muted-foreground">{s.count}</span>
              </button>
            ))}
          </nav>
          <p className="px-2.5 pt-2 text-xs text-muted-foreground">
            List built {catalogue.built ? ago(catalogue.built) : "never"}.{" "}
            {info?.runner !== "off" ? <button type="button" className="underline" onClick={refresh}>Refresh</button> : <code>python -m tests catalogue</code>}
          </p>
        </CardContent>
      </Card>
      <div className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-full sm:w-80">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search tests, e.g. otp, hinglish, LLM01" className="pl-8" />
          </div>
          <span className="text-sm text-muted-foreground">{rows.length} tests</span>
          {suite !== "all" && (() => {
            const s = suites.find((x) => x.id === suite);
            return s ? <span className="flex items-center gap-2 sm:ml-auto"><CostBadge cost={s.cost} />
              <Button size="sm" onClick={() => onRun(s.id, {})}><Play className="size-4" /> Run all</Button></span> : null;
          })()}
          {total === 0 && <Button size="sm" variant="outline" onClick={refresh}><RefreshCw className="size-4" /> Build the list</Button>}
        </div>
        <ul className="divide-y rounded-md border">
          {rows.slice(0, LIMIT).map(({ suite: sid, t }) => {
            const p = only(sid, t);
            return (
              <li key={`${sid}:${t.id}`} className="flex min-w-0 items-start gap-3 p-2.5">
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="break-words text-sm font-medium">{t.name}</p>
                  {(t.doc || t.file_doc) && <p className="break-words text-xs text-muted-foreground">{t.doc || t.file_doc}</p>}
                  <div className="flex flex-wrap gap-1">
                    {suite === "all" && <Badge variant="secondary" className="font-normal">{suites.find((s) => s.id === sid)?.title ?? sid}</Badge>}
                    <Badge variant="outline" className="max-w-full truncate font-normal text-muted-foreground">{t.group}</Badge>
                    {(t.tags ?? []).filter((x) => x && !t.group.includes(x)).slice(0, 5).map((x) => (
                      <Badge key={x} variant="outline" className="font-normal">{x}</Badge>
                    ))}
                  </div>
                </div>
                {p && (
                  <Button size="sm" variant="ghost" className="shrink-0" onClick={() => onRun(sid, p)} aria-label={`Run ${t.name}`}>
                    <Play className="size-4" /> <span className="hidden sm:inline">Run</span>
                  </Button>
                )}
              </li>
            );
          })}
          {rows.length > LIMIT && <li className="p-2.5 text-sm text-muted-foreground">Showing {LIMIT} of {rows.length}: search to narrow down.</li>}
          {!rows.length && <li className="p-2.5 text-sm text-muted-foreground">No tests match.</li>}
        </ul>
      </div>
    </div>
  );
}
