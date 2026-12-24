"use client";

// Knowledge base: add anything (files, folder, ZIP) in the order check, decide, start, review; see what is embedded and
// what waits; find, switch and inspect every document. Plus a search box showing which passages a question would use.
import { ChevronDown, ChevronUp, Download } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { CheckPanel } from "@/components/kb/check-panel";
import { DocumentView } from "@/components/kb/document-view";
import { type Act, Confirm, count, Stat } from "@/components/kb/parts";
import { ProgressPanel, ReviewPanel } from "@/components/kb/progress-panel";
import { SearchPanel } from "@/components/kb/search-panel";
import { SingleFile } from "@/components/kb/single-file";
import { UploadPanel } from "@/components/kb/upload-panel";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { kb, type KbKind, type KbRow, type KbState, type KbStatus } from "@/lib/api";
import { cn } from "@/lib/utils";

const PAGE = 50;
const STATES: Record<KbState, { name: string; look: string }> = {
  live: { name: "Used for answers", look: "border-success/40 text-success" },
  pending: { name: "Being added", look: "border-warning/40 text-warning" },
  ready: { name: "Waits for review", look: "border-warning/40 text-warning" },
  failed: { name: "Failed", look: "border-destructive/40 text-destructive" },
  off: { name: "Off", look: "text-muted-foreground" },
  stored: { name: "Stored only", look: "text-muted-foreground" },
};

export default function KnowledgeBase() {
  const [status, setStatus] = useState<KbStatus | null>(null);
  const [kinds, setKinds] = useState<KbKind[]>([]);
  const [error, setError] = useState("");
  const [lost, setLost] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [tick, setTick] = useState(0); // counts up when the documents may have changed

  const refresh = useCallback(async () => {
    try {
      setStatus(await kb.status());
      setLost(false);
    } catch {
      setLost(true);
    }
  }, []);
  const changed = useCallback(() => { setTick((t) => t + 1); void refresh(); }, [refresh]);

  useEffect(() => void refresh(), [refresh]);
  useEffect(() => {
    if (lost) { // the brain is starting or restarting: keep trying, then load what is missing
      const t = setInterval(() => void refresh(), 4000);
      return () => clearInterval(t);
    }
    kb.kinds().then(setKinds, () => undefined);
    setTick((n) => n + 1);
  }, [lost, refresh]);

  const current = status?.uploads.find((u) => ["checking", "decide", "adding"].includes(u.status));
  const working = !!status && (status.passages.waiting > 0 || (status.documents.pending ?? 0) > 0 || (!!current && current.status !== "decide"));
  useEffect(() => {
    if (!working) return;
    const t = setInterval(() => void refresh(), 2000);
    return () => clearInterval(t);
  }, [working, refresh]);
  // the list follows the work: it is loaded again when the number of documents in some state changed
  const states = JSON.stringify(status?.documents ?? {});
  useEffect(() => setTick((n) => n + 1), [states]);

  // A file dropped outside a drop zone would otherwise make the browser leave the page to open it.
  useEffect(() => {
    const stop = (e: DragEvent) => e.preventDefault();
    window.addEventListener("dragover", stop);
    window.addEventListener("drop", stop);
    return () => { window.removeEventListener("dragover", stop); window.removeEventListener("drop", stop); };
  }, []);

  const act: Act = async (label, fn) => {
    setError("");
    try {
      await fn();
      if (label) toast.success(label);
      changed();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  const docs = status?.documents ?? {};
  const latest = status?.uploads[0];
  return (
    <main className="mx-auto flex max-w-[1400px] flex-col gap-4 p-4">
      <div className="flex flex-wrap items-end gap-x-8 gap-y-3">
        <div className="mr-auto">
          <h1 className="text-xl font-semibold tracking-tight">Knowledge base</h1>
          <p className="text-sm text-muted-foreground">What the agent answers general questions from.</p>
        </div>
        {status && (
          <dl className="flex flex-wrap gap-x-8 gap-y-2">
            <Stat label="used for answers" value={count(docs.live ?? 0)} />
            <Stat label="passages in use" value={count(status.passages.live)} />
            <Stat label="passages waiting" value={count(status.passages.waiting)} />
          </dl>
        )}
      </div>

      {lost && <Alert variant="destructive"><AlertDescription>The brain does not answer. It may be starting (about a minute); this page tries again by itself.</AlertDescription></Alert>}
      {error && (
        <Alert variant="destructive">
          <AlertDescription className="flex items-center gap-2">
            <span className="mr-auto">{error}</span>
            <Button size="sm" variant="ghost" onClick={() => setError("")}>Dismiss</Button>
          </AlertDescription>
        </Alert>
      )}

      {status && <ProgressPanel status={status} onChanged={refresh} />}
      {latest?.status === "started" && latest.finished >= latest.total && latest.total > 0 && <ReviewPanel upload={latest} onOpen={setOpen} onChanged={changed} />}
      {latest?.status === "failed" && <Alert variant="destructive"><AlertDescription>The check of “{latest.name}” failed: {latest.error}. Nothing was added.</AlertDescription></Alert>}

      <div className="grid items-start gap-4 lg:grid-cols-2">
        <Card className="gap-4">
          <CardHeader>
            <CardTitle className="text-sm">Add to the knowledge base</CardTitle>
            <CardDescription>Adding never removes what is already here. The same file is never stored twice.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <UploadPanel busy={!!current || lost || !status} onChecked={() => void refresh()} onError={setError} />
            <details className="text-sm">
              <summary className="cursor-pointer text-muted-foreground">One file with its own title, date or sheets</summary>
              <div className="pt-3"><SingleFile onDone={(m) => { setError(""); toast.success(m); changed(); }} onError={setError} /></div>
            </details>
          </CardContent>
        </Card>
        <SearchPanel />
      </div>

      {current && current.status !== "decide" && (
        <Card><CardContent className="text-sm" aria-live="polite">
          <p className="font-medium">{current.status === "checking" ? "Checking" : "Adding"} “{current.name}”…</p>
          <p className="text-muted-foreground">{status?.step || "Starting"}. {current.status === "checking" && "Nothing is added before you have seen the result."}</p>
        </CardContent></Card>
      )}
      {current?.status === "decide" && <CheckPanel key={current.id} id={current.id} kinds={kinds} onChanged={changed} />}

      <Documents kinds={kinds} tick={tick} open={open} onOpen={setOpen} act={act} />
      {open && <DocumentView key={open} id={open} act={act} kinds={kinds} onClose={() => setOpen(null)} />}
    </main>
  );
}

function Documents({ kinds, tick, open, onOpen, act }: { kinds: KbKind[]; tick: number; open: string | null; onOpen: (id: string | null) => void; act: Act }) {
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("all");
  const [state, setState] = useState("all");
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<{ total: number; documents: KbRow[]; kinds: { kind: string; n: number; enabled: number }[] } | null>(null);

  useEffect(() => {
    const t = setTimeout(() => {
      kb.page({ q, kind: kind === "all" ? "" : kind, state: state === "all" ? "" : state, offset, limit: PAGE }).then(setPage, () => undefined);
    }, 200);
    return () => clearTimeout(t);
  }, [q, kind, state, offset, tick]);

  const name = (id: string) => kinds.find((k) => k.id === id)?.name ?? "Not sorted";
  const group = page?.kinds.find((k) => k.kind === kind);
  const total = page?.total ?? 0;
  return (
    <Card className="gap-0 py-0">
      <CardHeader className="border-b py-4">
        <CardTitle className="flex flex-wrap items-center gap-2 text-sm">
          <span className="mr-auto">Documents</span>
          <Button size="sm" variant="ghost" asChild title="Every vector in use, to load on another computer together with the same files">
            <a href={kb.vectorsUrl} download><Download /> Export vectors</a>
          </Button>
        </CardTitle>
        <CardDescription>Click a document to see its passages, versions and actions.</CardDescription>
        <div className="flex flex-wrap items-center gap-2 pt-2">
          <Input className="h-8 w-full sm:w-64" placeholder="Find by name or address…" aria-label="Find a document" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
          <Select value={kind} onValueChange={(v) => { setKind(v); setOffset(0); }}>
            <SelectTrigger size="sm" className="w-48" aria-label="Kind"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Every kind</SelectItem>
              {(page?.kinds ?? []).filter((k) => k.kind).map((k) => <SelectItem key={k.kind} value={k.kind}>{name(k.kind)} ({count(k.n)})</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={state} onValueChange={(v) => { setState(v); setOffset(0); }}>
            <SelectTrigger size="sm" className="w-44" aria-label="State"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Every state</SelectItem>
              {Object.entries(STATES).map(([id, s]) => <SelectItem key={id} value={id}>{s.name}</SelectItem>)}
            </SelectContent>
          </Select>
          {group && (group.enabled > 0 ? (
            <Confirm title={`Switch off all ${count(group.enabled)} documents of the kind “${name(kind)}”?`} action="Switch off"
                     text="They stop being used for answers at once. Nothing is deleted; you can switch them on again here."
                     onConfirm={() => void act(`${name(kind)}: switched off`, () => kb.bulk({ action: "disable", kind }))}
                     trigger={<Button size="sm" variant="outline">Switch this kind off</Button>} />
          ) : <Button size="sm" variant="outline" onClick={() => void act(`${name(kind)}: switched on`, () => kb.bulk({ action: "enable", kind }))}>Switch this kind on</Button>)}
          {state === "failed" && total > 0 && <Button size="sm" variant="outline" onClick={() => void act("Trying again", () => kb.bulk({ action: "retry", state: "failed" }))}>Try all again</Button>}
        </div>
      </CardHeader>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="pl-6">Document</TableHead><TableHead>Kind</TableHead><TableHead>State</TableHead>
            <TableHead className="text-right">Passages</TableHead><TableHead className="w-10" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {page?.documents.map((d) => {
            const selected = open === d.id;
            return (
              <TableRow key={d.id} onClick={() => onOpen(selected ? null : d.id)} data-state={selected ? "selected" : undefined} className="cursor-pointer">
                <TableCell className="max-w-xl pl-6">
                  <button className="text-left font-medium whitespace-normal">{d.title}</button>
                  <p className="text-xs whitespace-normal text-muted-foreground [overflow-wrap:anywhere]">
                    {[d.source || d.filename, d.options?.sheets?.length ? `only ${d.options.sheets.join(", ")}` : null, d.effective_from && `valid from ${d.effective_from}`,
                      d.tags?.offer_until && `offer until ${d.tags.offer_until}`, d.error].filter(Boolean).join(" · ")}
                  </p>
                </TableCell>
                <TableCell className="text-muted-foreground">{d.kind ? name(d.kind) : "-"}</TableCell>
                <TableCell><Badge variant="outline" className={cn(STATES[d.state].look)}>{STATES[d.state].name}</Badge></TableCell>
                <TableCell className="text-right tabular-nums">{count(d.chunks)}</TableCell>
                <TableCell className="pr-4 text-muted-foreground">{selected ? <ChevronUp className="size-4" /> : <ChevronDown className="size-4" />}</TableCell>
              </TableRow>
            );
          })}
          {page && !page.documents.length && (
            <TableRow><TableCell colSpan={5} className="py-8 text-center text-muted-foreground">
              {q || kind !== "all" || state !== "all" ? "No document matches." : "Nothing here yet. Drop files above."}
            </TableCell></TableRow>
          )}
        </TableBody>
      </Table>
      {total > PAGE && (
        <div className="flex items-center justify-end gap-2 border-t px-6 py-3 text-xs text-muted-foreground tabular-nums">
          <span className="mr-auto">{count(offset + 1)} to {count(Math.min(offset + PAGE, total))} of {count(total)}</span>
          <Button size="sm" variant="outline" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Back</Button>
          <Button size="sm" variant="outline" disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</Button>
        </div>
      )}
    </Card>
  );
}
