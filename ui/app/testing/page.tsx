"use client";

// The Testing page (ADR 0039): every test suite of the voice agent in one place. See what exists (Catalogue), how
// each suite is doing (Overview: last result and trend), every run with its results, logs and, for the voice engine
// test, the full engine view with recordings (Runs), what changed between two runs (Compare), and add conversation
// tests without code (Add a test). Runs start here when this brain allows it (TEST_RUNNER=local or queue); otherwise
// the page shows the command for a laptop, and results land here either way.
import { FlaskConical, ListTree, Play, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";

import { HistoryStrip, CostBadge, StatusBadge, ago, headline, secs } from "@/components/testing/bits";
import { Catalogue } from "@/components/testing/catalogue";
import { Compare } from "@/components/testing/compare";
import { Drafts } from "@/components/testing/drafts";
import { Launcher, type LaunchRequest } from "@/components/testing/launcher";
import { RunDetail } from "@/components/testing/run-detail";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { testing, type TsCatalogue, type TsInfo, type TsRun, type TsSuite } from "@/lib/api";
import { cn } from "@/lib/utils";

const TABS = ["overview", "runs", "catalogue", "compare", "add"] as const;
type Tab = (typeof TABS)[number];
const ALL = "__all__";

const RUNNER_TEXT: Record<string, string> = {
  off: "Runs start from a laptop (python -m tests run …); this page shows every result.",
  local: "Runs start on this machine, one at a time.",
  queue: "Runs go to the test-runner service (docker compose --profile test up -d tester).",
};

function readUrl() {
  if (typeof window === "undefined") return { tab: "overview" as Tab, run: "", suite: "" };
  const p = new URLSearchParams(window.location.search);
  const tab = (TABS as readonly string[]).includes(p.get("tab") ?? "") ? (p.get("tab") as Tab) : p.get("run") || p.get("suite") ? "runs" : "overview";
  return { tab, run: p.get("run") ?? "", suite: p.get("suite") ?? "" };
}

function SuiteCard({ s, runs, count, onOpen, onRun, onTests, canRun }: {
  s: TsSuite; runs: TsRun[]; count: number | undefined; onOpen: (id: string) => void; onRun: () => void; onTests: () => void; canRun: boolean;
}) {
  const last = runs[0];
  return (
    <Card className="min-w-0">
      <CardHeader className="gap-1.5 pb-3">
        <CardTitle className="flex min-w-0 items-center gap-2 text-base">
          <span className="truncate">{s.title}</span>
          {last && <StatusBadge status={last.status} className="ml-auto shrink-0" />}
        </CardTitle>
        <CardDescription className="line-clamp-2" title={s.what}>{s.what}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-2"><CostBadge cost={s.cost} /><HistoryStrip statuses={runs.map((r) => r.status)}
              titles={runs.map((r) => `${r.id} · ${r.status}`)} /></div>
        {last ? (
          <button type="button" onClick={() => onOpen(last.id)} className="block w-full min-w-0 rounded-md border p-2 text-left text-sm hover:bg-accent/40">
            <span className="block truncate">{headline(last) || last.title}</span>
            <span className="block text-xs text-muted-foreground">{ago(last.finished ?? last.created)}{last.summary?.seconds ? ` · ${secs(last.summary.seconds)}` : ""}{last.git?.commit ? ` · ${last.git.commit}` : ""}</span>
          </button>
        ) : <p className="text-sm text-muted-foreground">Not run yet.</p>}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant={canRun ? "default" : "outline"} onClick={onRun}><Play className="size-4" /> {canRun ? "Run" : "How to run"}</Button>
          <Button size="sm" variant="outline" onClick={onTests}>
            <ListTree className="size-4" /> {count ? `See the ${count} tests` : "What's in it"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function RunList({ runs, suites, suite, setSuite, onOpen }: {
  runs: TsRun[]; suites: TsSuite[]; suite: string; setSuite: (s: string) => void; onOpen: (id: string) => void;
}) {
  const [status, setStatus] = useState(ALL);
  const [q, setQ] = useState("");
  const shown = runs.filter((r) => (!suite || r.suite === suite) && (status === ALL || r.status === status)
    && (!q || `${r.id} ${r.title} ${JSON.stringify(r.params ?? {})} ${r.git?.commit ?? ""}`.toLowerCase().includes(q.toLowerCase())));
  return (
    <div className="space-y-3">
      <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
        <Select value={suite || ALL} onValueChange={(v) => setSuite(v === ALL ? "" : v)}>
          <SelectTrigger className="w-full sm:w-60"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Every suite</SelectItem>
            {suites.map((s) => <SelectItem key={s.id} value={s.id}>{s.title}</SelectItem>)}
          </SelectContent>
        </Select>
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger className="w-full sm:w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Any result</SelectItem>
            {["running", "queued", "passed", "failed", "error", "skipped", "cancelled"].map((s) => <SelectItem key={s} value={s}>{s[0].toUpperCase() + s.slice(1)}</SelectItem>)}
          </SelectContent>
        </Select>
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search runs (id, option, commit)" className="w-full sm:ml-auto sm:w-64" />
      </div>
      <ul className="divide-y rounded-md border">
        {shown.map((r) => (
          <li key={r.id}>
            <button type="button" onClick={() => onOpen(r.id)} className="grid w-full min-w-0 gap-1 p-3 text-left hover:bg-accent/40 sm:grid-cols-[7.5rem_minmax(0,1fr)_auto] sm:items-center sm:gap-3">
              <StatusBadge status={r.status} className="w-fit" />
              <span className="min-w-0">
                <span className="block truncate text-sm font-medium">{r.title}{r.legacy && <Badge variant="outline" className="ml-2 font-normal text-muted-foreground">engine test, earlier</Badge>}</span>
                <span className="block truncate text-xs text-muted-foreground">
                  {headline(r) || (r.status === "running" ? r.progress?.current : "")}
                  {Object.entries(r.params ?? {}).filter(([, v]) => v !== "" && v !== null && v !== undefined).slice(0, 3).map(([k, v]) => ` · ${k}=${String(v).slice(0, 30)}`).join("")}
                </span>
              </span>
              <span className="text-xs text-muted-foreground sm:text-right">
                {ago(r.created ?? r.started)}{r.summary?.seconds ? ` · ${secs(r.summary.seconds)}` : ""}<br className="hidden sm:block" />
                <span className="font-mono"> {r.git?.commit ?? ""}</span>
              </span>
            </button>
          </li>
        ))}
        {!shown.length && <li className="p-3 text-sm text-muted-foreground">No runs{suite || status !== ALL || q ? " match" : " yet"}.</li>}
      </ul>
    </div>
  );
}

export default function TestingPage() {
  const [info, setInfo] = useState<TsInfo | null>(null);
  const [runs, setRuns] = useState<TsRun[] | null>(null);
  const [catalogue, setCatalogue] = useState<TsCatalogue | null>(null);
  const [error, setError] = useState("");
  const [tab, setTabState] = useState<Tab>("overview");
  const [runId, setRunId] = useState("");
  const [suite, setSuite] = useState("");
  const [launch, setLaunch] = useState<LaunchRequest>(null);

  const [urlRead, setUrlRead] = useState(false);
  useEffect(() => {
    const u = readUrl();
    setTabState(u.tab);
    setRunId(u.run);
    setSuite(u.suite);
    setUrlRead(true);
  }, []);
  useEffect(() => {
    if (!urlRead) return; // never write the address before it was read (a shared link to a run must open that run)
    const p = new URLSearchParams();
    if (tab !== "overview") p.set("tab", tab);
    if (runId) p.set("run", runId);
    if (suite) p.set("suite", suite);
    const q = p.toString();
    window.history.replaceState(null, "", q ? `?${q}` : window.location.pathname);
  }, [urlRead, tab, runId, suite]);

  const load = useCallback(async () => {
    try {
      const [i, r] = await Promise.all([testing.info(), testing.runs()]);
      setInfo(i);
      setRuns(r);
      setError("");
    } catch (e) {
      setError(`Cannot reach the brain API: ${(e as Error).message}`);
    }
  }, []);
  const loadCatalogue = useCallback(() => testing.catalogue().then(setCatalogue).catch(() => setCatalogue({ built: null, suites: {} })), []);
  useEffect(() => { void load(); void loadCatalogue(); }, [load, loadCatalogue]);
  const anyLive = !!runs?.some((r) => !r.legacy && (r.status === "running" || r.status === "queued"));
  useEffect(() => {
    if (!anyLive) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [anyLive, load]);

  const bySuite = useMemo(() => {
    const m: Record<string, TsRun[]> = {};
    for (const r of runs ?? []) (m[r.suite] ??= []).push(r);
    return m;
  }, [runs]);
  const groups = useMemo(() => {
    const g = new Map<string, TsSuite[]>();
    for (const s of info?.suites ?? []) g.set(s.group, [...(g.get(s.group) ?? []), s]);
    return [...g.entries()];
  }, [info]);
  const totals = useMemo(() => {
    const last = Object.values(bySuite).map((r) => r[0]);
    return { suites: info?.suites.length ?? 0, green: last.filter((r) => r?.status === "passed").length,
             red: last.filter((r) => r && (r.status === "failed" || r.status === "error")).length,
             tests: Object.values(catalogue?.suites ?? {}).reduce((n, s) => n + s.count, 0), running: (runs ?? []).filter((r) => !r.legacy && r.status === "running").length };
  }, [bySuite, info, catalogue, runs]);

  const canRun = !!info && info.runner !== "off";
  const setTab = (t: string) => { setTabState(t as Tab); if (t !== "runs") setRunId(""); };
  const open = (id: string) => { setRunId(id); setTabState("runs"); window.scrollTo({ top: 0 }); };
  const run = (s: string, params: Record<string, unknown> = {}) => setLaunch({ suite: s, params });

  return (
    <main className="mx-auto max-w-[1280px] space-y-4 p-4">
      <Card>
        <CardHeader className="gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <CardTitle className="flex items-center gap-2"><FlaskConical className="size-5" /> Testing</CardTitle>
            <div className="ml-auto flex gap-2">
              <Button size="sm" variant="outline" onClick={() => { void load(); void loadCatalogue(); }}><RefreshCw className="size-4" /> Refresh</Button>
              <Button size="sm" onClick={() => run(info?.suites[0]?.id ?? "unit")} disabled={!info}><Play className="size-4" /> Run tests</Button>
            </div>
          </div>
          <CardDescription>
            Every test of the voice agent: code, safety, answers, voice and scale. {info ? RUNNER_TEXT[info.runner] : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {error && <p className="text-sm text-destructive">{error}</p>}
          {info && !info.tests_found && <p className="mb-2 text-sm text-muted-foreground">The tests folder is not on this server (normal in UAT): past results only.</p>}
          <dl className="grid grid-cols-2 gap-2 sm:grid-cols-5">
            {[["Suites", totals.suites], ["Tests and items", totals.tests], ["Last run passed", totals.green], ["Last run failed", totals.red], ["Running now", totals.running]].map(([k, v]) => (
              <div key={k} className="min-w-0 rounded-md border p-2">
                <dt className="truncate text-xs text-muted-foreground">{k}</dt>
                <dd className={cn("text-xl font-semibold tabular-nums", k === "Last run failed" && Number(v) > 0 && "text-destructive",
                                   k === "Last run passed" && Number(v) > 0 && "text-success")}>{runs || k === "Suites" ? v : "…"}</dd>
              </div>
            ))}
          </dl>
        </CardContent>
      </Card>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="w-full justify-start overflow-x-auto overflow-y-hidden sm:w-auto">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="runs">Runs{runs ? ` (${runs.length})` : ""}</TabsTrigger>
          <TabsTrigger value="catalogue">Catalogue</TabsTrigger>
          <TabsTrigger value="compare">Compare</TabsTrigger>
          <TabsTrigger value="add">Add a test</TabsTrigger>
        </TabsList>

        <TabsContent value="overview" className="mt-3 space-y-5">
          {!info && !error && <Skeleton className="h-64 w-full" />}
          {groups.map(([g, list]) => (
            <section key={g} className="space-y-2">
              <h2 className="text-sm font-semibold text-muted-foreground">{g}</h2>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {list.map((s) => <SuiteCard key={s.id} s={s} runs={bySuite[s.id] ?? []} count={catalogue?.suites[s.id]?.count} onOpen={open}
                                            onRun={() => run(s.id)} onTests={() => { setSuite(s.id); setTabState("catalogue"); window.scrollTo({ top: 0 }); }} canRun={canRun} />)}
              </div>
            </section>
          ))}
        </TabsContent>

        <TabsContent value="runs" className="mt-3">
          {runId ? <RunDetail id={runId} onBack={() => { setRunId(""); void load(); }} onRerun={(s, p) => run(s, p)} />
            : runs ? <RunList runs={runs} suites={info?.suites ?? []} suite={suite} setSuite={setSuite} onOpen={open} />
              : <Skeleton className="h-64 w-full" />}
        </TabsContent>

        <TabsContent value="catalogue" className="mt-3">
          <Catalogue info={info} catalogue={catalogue} suite={suite} setSuite={setSuite} onRun={run} />
        </TabsContent>

        <TabsContent value="compare" className="mt-3">
          <Compare info={info} runs={runs ?? []} />
        </TabsContent>

        <TabsContent value="add" className="mt-3">
          <Drafts canRun={canRun} onRun={run} />
        </TabsContent>
      </Tabs>

      <Launcher info={info} request={launch} onClose={() => setLaunch(null)} onStarted={(r) => { void load(); open(r.id); }} />
    </main>
  );
}
