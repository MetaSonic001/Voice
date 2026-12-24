"use client";

// The check of an upload: what needs an answer, what we suggest, and what goes in. A person decides; then it starts.
import { ChevronDown, ChevronRight, Play } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import { about, Confirm, count } from "@/components/kb/parts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { kb, type KbDecision, type KbFile, type KbKind, type KbPreview, type KbUpload } from "@/lib/api";
import { cn } from "@/lib/utils";

const SUGGESTION: Record<string, string> = { ended: "offers that have ended", older: "older copies of rates or charges" };
const NOT_USED: Record<string, string> = { same: "already in the knowledge base", skipped: "the same as another file, or empty", unsupported: "a type that can't be read", failed: "no text in them" };
type Filter = { status?: string; kind?: string; folder?: string; suggestion?: string };

export function CheckPanel({ id, kinds, onChanged }: { id: string; kinds: KbKind[]; onChanged: () => void }) {
  const [up, setUp] = useState<KbUpload | null>(null);
  const [open, setOpen] = useState<string | null>(null); // the kind whose folders are shown
  const [files, setFiles] = useState<{ title: string; filter: Filter } | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const [reviewFirst, setReviewFirst] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => kb.getUpload(id).then(setUp, (e) => toast.error((e as Error).message)), [id]);
  useEffect(() => void load(), [load]);

  if (!up) return <Card><CardContent className="text-sm text-muted-foreground">Loading the check…</CardContent></Card>;

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await load();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const decide = (body: Parameters<typeof kb.decide>[1]) => act(() => kb.decide(id, body));
  const name = (kind: string) => kinds.find((k) => k.id === kind)?.name ?? kind;
  const sum = (key: "files" | "left_out" | "passages" | "words_chosen" | "to_embed_chosen", kind?: string) =>
    up.groups.filter((g) => !kind || g.kind === kind).reduce((n, g) => n + g[key], 0);
  const undecided = up.questions.filter((q) => !q.decision);
  const chosen = sum("files") - sum("left_out") - undecided.length;
  const byKind = [...new Set(up.groups.map((g) => g.kind))].sort((a, b) => sum("files", b) - sum("files", a));
  const time = about(sum("words_chosen") / up.words_per_s);

  return (
    <Card className="gap-0 py-0">
      <CardHeader className="border-b py-4">
        <CardTitle className="text-sm">Check before adding: {up.name}</CardTitle>
        <CardDescription>
          {count(sum("files"))} files can be added. Nothing has been added yet, and nothing was chosen for you.
          {up.new_versions > 0 && ` ${count(up.new_versions)} are new versions of documents that are already here; the old versions are kept.`}
        </CardDescription>
      </CardHeader>

      {up.questions.length > 0 && (
        <section className="space-y-3 border-b px-6 py-4">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="mr-auto text-sm font-medium">
              1. Needs your answer <span className={cn("font-normal", undecided.length ? "text-warning" : "text-success")}>{undecided.length ? `(${undecided.length} left)` : "(all answered)"}</span>
            </h3>
            {undecided.length > 1 && (
              <>
                <Button size="sm" variant="outline" disabled={busy} onClick={() => void decide({ decision: "leave", ids: undecided.map((q) => q.id) })}>Leave out all {undecided.length}</Button>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => void decide({ decision: "use", ids: undecided.map((q) => q.id) })}>Use all</Button>
              </>
            )}
          </div>
          <ul className="max-h-96 divide-y overflow-y-auto rounded-md border">
            {up.questions.map((q) => (
              <li key={q.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2 text-sm">
                <div className="min-w-0 flex-1 basis-64">
                  <p className="font-medium [overflow-wrap:anywhere]">{q.plan.title}</p>
                  <p className="text-xs text-muted-foreground">{q.plan.question}</p>
                </div>
                <div className="flex flex-wrap gap-1">
                  <Button size="sm" variant="ghost" onClick={() => setPreview(q.id)}>Look inside</Button>
                  {(q.plan.replaces ? [["use", "New version"], ["separate", "Another document"], ["leave", "Leave out"]] : [["use", "Use it"], ["leave", "Leave out"]]).map(([value, label]) => (
                    <Button key={value} size="sm" variant={q.decision === value ? "default" : "outline"} aria-pressed={q.decision === value} disabled={busy}
                            onClick={() => void decide({ decision: value as KbDecision, ids: [q.id] })}>{label}</Button>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {up.suggestions.length > 0 && (
        <section className="space-y-2 border-b px-6 py-4">
          <h3 className="text-sm font-medium">{up.questions.length ? "2. " : "1. "}Suggestions <span className="font-normal text-muted-foreground">(not applied; up to you)</span></h3>
          {up.suggestions.map((s) => (
            <div key={s.code} className="flex flex-wrap items-center gap-2 text-sm">
              <p className="min-w-0 flex-1 basis-64">
                {count(s.files)} {SUGGESTION[s.code] ?? s.code}: consider leaving them out.
                <span className="block text-xs text-muted-foreground">For example: {s.example}{s.code === "ended" && " If kept, they rank below everything else."}</span>
              </p>
              <Button size="sm" variant="ghost" onClick={() => setFiles({ title: SUGGESTION[s.code] ?? s.code, filter: { status: "ready", suggestion: s.code } })}>Show them</Button>
              {s.left_out < s.files
                ? <Button size="sm" variant="outline" disabled={busy} onClick={() => void decide({ decision: "leave", suggestion: s.code })}>Leave them out</Button>
                : <Button size="sm" variant="outline" disabled={busy} onClick={() => void decide({ decision: null, suggestion: s.code })}>Put them back</Button>}
            </div>
          ))}
        </section>
      )}

      <section className="border-b py-4">
        <h3 className="px-6 pb-2 text-sm font-medium">What goes in</h3>
        <ul className="divide-y border-t">
          {byKind.map((kind) => {
            const folders = up.groups.filter((g) => g.kind === kind);
            const n = sum("files", kind), out = sum("left_out", kind), weight = kinds.find((k) => k.id === kind)?.weight ?? 1;
            return (
              <li key={kind}>
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-6 py-2 text-sm">
                  <button className="flex min-w-0 flex-1 basis-56 items-center gap-2 text-left" aria-expanded={open === kind} onClick={() => setOpen(open === kind ? null : kind)}>
                    {open === kind ? <ChevronDown className="size-4 shrink-0" /> : <ChevronRight className="size-4 shrink-0" />}
                    <span className="min-w-0">
                      <span className={cn("font-medium", out === n && "text-muted-foreground line-through")}>{name(kind)}</span>
                      <span className="block text-xs text-muted-foreground">
                        {count(n)} files · {count(sum("passages", kind))} passages · {about(sum("words_chosen", kind) / up.words_per_s)}
                        {weight < 1 && ` · ranks lower (${weight})`}{out > 0 && out < n && ` · ${count(out)} left out`}
                      </span>
                    </span>
                  </button>
                  <Button size="sm" variant="ghost" onClick={() => setFiles({ title: name(kind), filter: { status: "ready", kind } })}>Files</Button>
                  <Toggle out={out} n={n} busy={busy} onSet={(d) => void decide({ decision: d, kind })} />
                </div>
                {open === kind && (
                  <ul className="max-h-80 overflow-y-auto border-t bg-muted/40">
                    {folders.map((g) => (
                      <li key={g.folder} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5 pr-6 pl-12 text-xs">
                        <span className={cn("min-w-0 flex-1 basis-48 [overflow-wrap:anywhere]", g.left_out === g.files && "text-muted-foreground line-through")}>
                          {g.folder || "(top level)"} <span className="text-muted-foreground">· {count(g.files)} files · {count(g.passages)} passages</span>
                        </span>
                        <Button size="sm" variant="ghost" className="h-7 text-xs" onClick={() => setFiles({ title: `${name(kind)}: ${g.folder || "top level"}`, filter: { status: "ready", kind, folder: g.folder } })}>Files</Button>
                        <Toggle small out={g.left_out} n={g.files} busy={busy} onSet={(d) => void decide({ decision: d, kind, folder: g.folder })} />
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
        <div className="flex flex-wrap gap-x-4 gap-y-1 px-6 pt-3 text-xs text-muted-foreground">
          {Object.entries(NOT_USED).filter(([s]) => up.statuses[s]).map(([s, words]) => (
            <button key={s} className="underline underline-offset-4" onClick={() => setFiles({ title: `Not added: ${words}`, filter: { status: s } })}>{count(up.statuses[s])} {words}</button>
          ))}
        </div>
      </section>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-3 px-6 py-4">
        <div className="min-w-0 flex-1 basis-64 text-sm">
          <p className="font-medium">{count(Math.max(0, chosen))} files, {count(sum("to_embed_chosen"))} passages to embed: {time}</p>
          <label className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
            <input type="checkbox" className="accent-primary" checked={reviewFirst} onChange={(e) => setReviewFirst(e.target.checked)} />
            Don&apos;t use them for answers until I have reviewed the result
          </label>
        </div>
        <Confirm title="Discard this upload?" action="Discard" text="The uploaded files are removed. Documents that are already in the knowledge base are not touched."
                 onConfirm={() => void act(() => kb.discardUpload(id)).then(onChanged)} trigger={<Button variant="ghost" disabled={busy}>Discard</Button>} />
        <Button disabled={busy || undecided.length > 0 || chosen <= 0} onClick={() => void kb.startUpload(id, reviewFirst).then(onChanged, (e) => toast.error((e as Error).message))}>
          <Play /> {undecided.length ? `Answer ${undecided.length} first` : "Start"}
        </Button>
      </div>

      <FilesSheet uploadId={id} show={files} onClose={() => { setFiles(null); void load(); }} onPreview={setPreview} />
      <PreviewSheet uploadId={id} fileId={preview} onClose={() => setPreview(null)} />
    </Card>
  );
}

function Toggle({ out, n, busy, small, onSet }: { out: number; n: number; busy: boolean; small?: boolean; onSet: (d: KbDecision | null) => void }) {
  return (
    <Button size="sm" variant="outline" disabled={busy} className={cn("w-24", small && "h-7 text-xs")} onClick={() => onSet(out === n ? null : "leave")}>
      {out === n ? "Put back" : "Leave out"}
    </Button>
  );
}

function FilesSheet({ uploadId, show, onClose, onPreview }: { uploadId: string; show: { title: string; filter: Filter } | null; onClose: () => void; onPreview: (id: string) => void }) {
  const [q, setQ] = useState("");
  const [page, setPage] = useState<{ total: number; files: KbFile[] }>({ total: 0, files: [] });
  const load = useCallback(async (offset = 0) => {
    if (!show) return;
    const got = await kb.uploadFiles(uploadId, { ...show.filter, q, offset });
    setPage((p) => ({ total: got.total || (offset ? p.total : 0), files: offset ? [...p.files, ...got.files] : got.files }));
  }, [show, q, uploadId]);
  useEffect(() => { const t = setTimeout(() => void load(), 200); return () => clearTimeout(t); }, [load]);

  const set = async (f: KbFile) => {
    const decision = f.decision === "leave" ? null : "leave";
    await kb.decide(uploadId, { decision, ids: [f.id] }).catch((e) => toast.error((e as Error).message));
    setPage((p) => ({ ...p, files: p.files.map((x) => (x.id === f.id ? { ...x, decision } : x)) }));
  };
  return (
    <Sheet open={!!show} onOpenChange={(o) => { if (!o) { setQ(""); onClose(); } }}>
      <SheetContent className="w-full gap-0 sm:max-w-2xl">
        <SheetHeader><SheetTitle>{show?.title}</SheetTitle><SheetDescription>{count(page.total)} files</SheetDescription></SheetHeader>
        <div className="px-4 pb-3"><Input placeholder="Find by name or address…" aria-label="Find a file" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        <ul className="min-h-0 flex-1 divide-y overflow-y-auto border-t">
          {page.files.map((f) => (
            <li key={f.id} className="flex flex-wrap items-center gap-2 px-4 py-2 text-sm">
              <div className="min-w-0 flex-1 basis-56">
                <p className={cn("[overflow-wrap:anywhere]", f.decision === "leave" && "text-muted-foreground line-through")}>{f.plan.title ?? f.path.split("/").pop()}</p>
                <p className="text-xs [overflow-wrap:anywhere] text-muted-foreground">{f.reason ?? f.plan.suggestion?.why ?? f.path}{f.plan.passages ? ` · ${f.plan.passages} passages` : ""}</p>
              </div>
              {f.status === "ready" && (
                <>
                  <Button size="sm" variant="ghost" onClick={() => onPreview(f.id)}>Look inside</Button>
                  <Button size="sm" variant="outline" className="w-24" onClick={() => void set(f)}>{f.decision === "leave" ? "Put back" : "Leave out"}</Button>
                </>
              )}
            </li>
          ))}
          {page.files.length < page.total && <li className="p-3 text-center"><Button size="sm" variant="ghost" onClick={() => void load(page.files.length)}>Show more</Button></li>}
        </ul>
      </SheetContent>
    </Sheet>
  );
}

/** A file as the agent would read it, next to every line cleaning takes out. */
function PreviewSheet({ uploadId, fileId, onClose }: { uploadId: string; fileId: string | null; onClose: () => void }) {
  const [data, setData] = useState<KbPreview | null>(null);
  const [error, setError] = useState("");
  const [asIs, setAsIs] = useState(false);
  useEffect(() => {
    setData(null);
    setError("");
    if (fileId) kb.preview(fileId).then(setData, (e) => setError((e as Error).message));
  }, [fileId, asIs]);
  useEffect(() => setAsIs(false), [fileId]);
  const keep = async (value: boolean) => {
    if (!fileId) return;
    await kb.decide(uploadId, { ids: [fileId], as_is: value }).catch((e) => toast.error((e as Error).message));
    setAsIs(value);
  };
  return (
    <Sheet open={!!fileId} onOpenChange={(o) => { if (!o) onClose(); }}>
      <SheetContent className="w-full gap-0 sm:max-w-2xl">
        <SheetHeader>
          <SheetTitle className="pr-6">{data?.title ?? "Reading the file…"}</SheetTitle>
          <SheetDescription>{error || (data && `${count(data.count)} passages, ${count(data.removed_count)} lines removed by cleaning`)}</SheetDescription>
        </SheetHeader>
        {data && (
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto border-t p-4 text-xs">
            {(data.removed_count > 0 || asIs) && (
              <section className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="mr-auto text-sm font-medium">Removed</h4>
                  <Button size="sm" variant="outline" onClick={() => void keep(!asIs)}>{asIs ? "Clean it again" : "Keep the text exactly as it is"}</Button>
                </div>
                <ul className="max-h-48 divide-y overflow-y-auto rounded-md border">
                  {data.removed.map((r, i) => <li key={i} className="flex gap-3 px-3 py-1.5"><span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{r.text}</span><span className="shrink-0 text-muted-foreground">{r.why}</span></li>)}
                </ul>
              </section>
            )}
            <section className="space-y-2">
              <h4 className="text-sm font-medium">What the agent would read{data.count > data.passages.length && ` (first ${data.passages.length})`}</h4>
              {data.passages.map((p, i) => (
                <div key={i} className="rounded-md border p-3">
                  <p className="mb-1.5 text-muted-foreground">{p.section_path}</p>
                  <p className="leading-relaxed whitespace-pre-wrap [overflow-wrap:anywhere]">{p.text}</p>
                </div>
              ))}
            </section>
          </div>
        )}
      </SheetContent>
    </Sheet>
  );
}
