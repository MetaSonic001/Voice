"use client";

// Every test there is, before running anything: a suite list on the left; on the right the suite's files, each with
// what it is for, and the tests in it with what each one checks. Searchable; a single test (or pack item) can be run
// on its own. The brain reads all of it from the test files (nothing is run), so a test added or removed in git shows
// here at the next load.
import { FileCode2, Play, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { CostBadge, ago } from "@/components/testing/bits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { type TsCatalogue, type TsInfo, type TsTest } from "@/lib/api";
import { cn } from "@/lib/utils";

const LIMIT = 300;

/** What to pass to run just this one test. */
function only(suite: string, t: TsTest): Record<string, unknown> | null {
  if (["unit", "integration", "security", "resilience"].includes(suite)) {
    const fn = t.name.split("[")[0].split("::").pop() ?? t.name;
    return { match: fn };
  }
  if (suite === "conversation") {
    const pack = t.group.split(" · ")[0];
    return { pack, only: t.id };
  }
  if (suite === "golden" || suite === "redteam") return { only: t.id };
  if (suite === "voice-engine") return { calls: t.id };
  return null;
}

/** test_otp_never_reaches_the_llm → "Otp never reaches the llm" (the function name stays in the tooltip). */
function readable(name: string): string {
  const fn = name.split("::").pop() ?? name;
  if (!fn.startsWith("test")) return name;
  const words = fn.replace(/^test_?/, "").replace(/_/g, " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : fn;
}

export function Catalogue({ info, catalogue, suite, setSuite, onRun }: {
  info: TsInfo | null; catalogue: TsCatalogue | null; suite: string; setSuite: (s: string) => void;
  onRun: (suite: string, params: Record<string, unknown>) => void;
}) {
  const [q, setQ] = useState("");
  const suites = info?.suites ?? [];
  const current = suite || "all";
  const sel = suites.find((s) => s.id === current);
  const entry = sel ? catalogue?.suites[sel.id] : undefined;

  // rows grouped by file (a pytest file, a pack, calls.py), in file order
  const groups = useMemo(() => {
    if (!catalogue) return [];
    const needle = q.trim().toLowerCase();
    const out = new Map<string, { suite: string; file: string; doc: string; tests: TsTest[] }>();
    for (const [sid, s] of Object.entries(catalogue.suites)) {
      if (current !== "all" && sid !== current) continue;
      const docs = new Map((s.files ?? []).map((f) => [f.file, f.doc]));
      for (const t of s.tests) {
        if (needle && !`${t.id} ${t.name} ${readable(t.name)} ${t.group} ${t.doc ?? ""} ${t.file_doc ?? ""} ${(t.tags ?? []).join(" ")}`.toLowerCase().includes(needle)) continue;
        const file = t.file || t.group;
        const key = `${sid}:${file}`;
        if (!out.has(key)) out.set(key, { suite: sid, file, doc: docs.get(file) || t.file_doc || "", tests: [] });
        out.get(key)!.tests.push(t);
      }
    }
    return [...out.values()];
  }, [catalogue, current, q]);
  const shown = groups.reduce((n, g) => n + g.tests.length, 0);
  const cases = groups.reduce((n, g) => n + g.tests.reduce((m, t) => m + (t.cases ?? 1), 0), 0); // as the suite counts them
  const total = Object.values(catalogue?.suites ?? {}).reduce((n, s) => n + s.count, 0);

  if (!catalogue) return <Skeleton className="h-72 w-full" />;
  let left = LIMIT;
  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_minmax(0,1fr)]">
      <Card className="h-fit min-w-0">
        <CardContent className="space-y-1 p-2">
          <nav aria-label="Suites" className="flex gap-1 overflow-x-auto lg:flex-col lg:overflow-visible">
            {[{ id: "all", title: "Every test", count: total }, ...suites.map((s) => ({ id: s.id, title: s.title, count: catalogue.suites[s.id]?.count ?? 0 }))].map((s) => (
              <button key={s.id} type="button" onClick={() => setSuite(s.id === "all" ? "" : s.id)} aria-pressed={current === s.id}
                      className={cn("flex shrink-0 items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-sm whitespace-nowrap",
                                    current === s.id ? "bg-secondary font-medium" : "hover:bg-accent/50")}>
                <span className="truncate">{s.title}</span><span className="tabular-nums text-xs text-muted-foreground">{s.count}</span>
              </button>
            ))}
          </nav>
          <p className="px-2.5 pt-2 text-xs text-muted-foreground">
            {info && !info.tests_found ? "The tests folder is not on this server, so there is nothing to list."
              : `Read from the test files${catalogue.built ? ` ${ago(catalogue.built)}` : ""}: a test added or removed shows at the next load.`}
          </p>
        </CardContent>
      </Card>

      <div className="min-w-0 space-y-3">
        {sel && (
          <div className="space-y-2 rounded-md border p-3">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-medium">{sel.title}</h3>
              <CostBadge cost={sel.cost} />
              <Button size="sm" className="ml-auto" onClick={() => onRun(sel.id, {})}><Play className="size-4" /> Run all</Button>
            </div>
            <p className="text-sm text-muted-foreground">{sel.what}</p>
            <p className="text-xs text-muted-foreground">
              {entry?.count ?? 0} tests{entry?.files?.length ? ` in ${entry.files.length} ${entry.files.length === 1 ? "file" : "files"}` : ""}
              {sel.path ? ` · folder ${sel.path}` : ""}
              {entry?.source?.startsWith("last run") ? " · these are built by running code, so they are listed from the latest run" : ""}
              {entry?.source === "none" ? " · these are built by running code: they are listed after the first run" : ""}
            </p>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative w-full sm:w-80">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search tests, e.g. otp, hinglish, LLM01" className="pl-8" />
          </div>
          <span className="text-sm text-muted-foreground">{cases} tests</span>
        </div>

        <div className="space-y-3">
          {groups.map((g) => {
            if (left <= 0) return null;
            const tests = g.tests.slice(0, left);
            left -= tests.length;
            return (
              <section key={`${g.suite}:${g.file}`} className="min-w-0 rounded-md border">
                <header className="space-y-1 border-b bg-muted/40 p-2.5">
                  <p className="flex min-w-0 items-center gap-2 text-sm font-medium">
                    <FileCode2 className="size-4 shrink-0 text-muted-foreground" />
                    <span className="truncate font-mono text-xs" title={g.file}>{g.file}</span>
                    <span className="ml-auto shrink-0 text-xs font-normal text-muted-foreground">{g.tests.reduce((m, t) => m + (t.cases ?? 1), 0)}</span>
                  </p>
                  {g.doc && <p className="break-words text-xs text-muted-foreground">{g.doc}</p>}
                  {current === "all" && <Badge variant="secondary" className="font-normal">{suites.find((s) => s.id === g.suite)?.title ?? g.suite}</Badge>}
                </header>
                <ul className="divide-y">
                  {tests.map((t) => {
                    const p = only(g.suite, t);
                    return (
                      <li key={t.id} className="flex min-w-0 items-start gap-3 p-2.5">
                        <div className="min-w-0 flex-1 space-y-1">
                          <p className="break-words text-sm font-medium" title={t.name}>
                            {readable(t.name)}{t.cases && t.cases > 1 ? <span className="font-normal text-muted-foreground"> · {t.cases} cases</span> : null}
                          </p>
                          {t.doc && t.doc !== t.name && <p className="break-words text-xs text-muted-foreground">{t.doc}</p>}
                          <div className="flex flex-wrap gap-1">
                            {!t.file && <Badge variant="outline" className="max-w-full truncate font-normal text-muted-foreground">{t.group}</Badge>}
                            {(t.tags ?? []).filter((x) => x && !t.group.includes(x)).slice(0, 5).map((x) => (
                              <Badge key={x} variant="outline" className="font-normal">{x}</Badge>
                            ))}
                          </div>
                        </div>
                        {p && (
                          <Button size="sm" variant="ghost" className="shrink-0" onClick={() => onRun(g.suite, p)} aria-label={`Run ${t.name}`}>
                            <Play className="size-4" /> <span className="hidden sm:inline">Run</span>
                          </Button>
                        )}
                      </li>
                    );
                  })}
                </ul>
              </section>
            );
          })}
          {shown > LIMIT && <p className="text-sm text-muted-foreground">Showing {LIMIT} of {shown}: pick a suite or search to narrow down.</p>}
          {!shown && <p className="rounded-md border p-2.5 text-sm text-muted-foreground">{q ? "No tests match." : "No tests listed for this suite."}</p>}
        </div>
      </div>
    </div>
  );
}
