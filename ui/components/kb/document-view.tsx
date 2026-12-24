"use client";

// One document: its details, versions, passages, and what cleaning took out of its file.
import { RefreshCw, Trash2, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { type Act, Confirm, count, DropZone, Field, rejectReason, size } from "@/components/kb/parts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { type Chunk, type DocDetail, kb, type KbCleaning, type KbKind } from "@/lib/api";

/** Every line cleaning removed, with the reason. Loaded when opened: the file is read again for it. */
function Cleaning({ id, asIs, onAsIs }: { id: string; asIs: boolean; onAsIs: (asIs: boolean) => void }) {
  const [data, setData] = useState<KbCleaning | null>(null);
  const [error, setError] = useState("");
  return (
    <section className="border-t px-6 py-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="mr-auto text-xs font-medium tracking-wide text-muted-foreground uppercase">Cleaning</h3>
        <Button size="sm" variant="outline" onClick={() => onAsIs(!asIs)}>{asIs ? "Clean this file" : "Keep the text exactly as it is"}</Button>
        {!data && <Button size="sm" variant="outline" onClick={() => kb.cleaning(id).then(setData, (e) => setError((e as Error).message))}>Show what was removed</Button>}
      </div>
      {error && <p className="mt-2 text-xs text-destructive">{error}</p>}
      {data && (
        <div className="mt-3 space-y-2 text-xs">
          <p className="text-muted-foreground">
            {data.count === 0 ? "Nothing was removed." : `${count(data.count)} lines removed. The uploaded file itself is unchanged.`}
          </p>
          {data.count > 0 && (
            <ul className="max-h-64 divide-y overflow-y-auto rounded-md border">
              {data.lines.map((l, i) => (
                <li key={i} className="flex gap-3 px-3 py-1.5"><span className="min-w-0 flex-1 [overflow-wrap:anywhere]">{l.text}</span><span className="shrink-0 text-muted-foreground">{l.why}</span></li>
              ))}
            </ul>
          )}
        </div>
      )}
    </section>
  );
}

export function DocumentView({ id, act, kinds, onClose }: { id: string; act: Act; kinds: KbKind[]; onClose: () => void }) {
  const [doc, setDoc] = useState<DocDetail | null>(null);
  const [chunks, setChunks] = useState<Chunk[]>([]);
  const [filter, setFilter] = useState("");
  const [title, setTitle] = useState("");
  const [validFrom, setValidFrom] = useState("");
  const ref = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    const d = await kb.get(id);
    setDoc(d);
    setTitle(d.title);
    setValidFrom(d.versions.find((v) => v.version_no === d.current_version)?.effective_from ?? "");
    setChunks(d.current_version ? (await kb.chunks(id).catch(() => ({ chunks: [] as Chunk[] }))).chunks : []);
  }, [id]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (doc) ref.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [doc?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!doc) return <Card><CardContent className="text-sm text-muted-foreground">Loading…</CardContent></Card>;
  const shown = filter ? chunks.filter((c) => `${c.section_path} ${c.text}`.toLowerCase().includes(filter.toLowerCase())) : chunks;
  const kind = doc.tags?.doc_type ?? "";
  const run = async (label: string, fn: () => Promise<unknown>) => { await act(label, fn); await load(); };
  const replace = (f: File) => {
    const why = rejectReason(f);
    if (why) return void act("", () => Promise.reject(new Error(why)));
    void run(`Uploaded a new version of ${doc.title}`, () => kb.replace(id, f));
  };

  return (
    <Card ref={ref} className="scroll-mt-20 gap-0 py-0">
      <div className="flex flex-wrap items-center gap-3 border-b px-6 py-4">
        <h2 className="font-semibold">{doc.title}</h2>
        <Badge variant="outline" className={doc.searchable ? "border-success/40 text-success" : "text-muted-foreground"}>
          {doc.searchable ? "Used for answers" : "Not used for answers"}
        </Badge>
        <Button size="sm" variant="ghost" className="ml-auto" onClick={onClose}><X /> Close</Button>
      </div>

      <div className="grid gap-6 p-6 lg:grid-cols-2">
        <section className="space-y-3">
          <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Details</h3>
          <div className="flex items-end gap-2">
            <Field label="Title" className="flex-1"><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
            <Button variant="outline" disabled={title === doc.title || !title.trim()} onClick={() => void run("Renamed", () => kb.update(id, { title }))}>Save</Button>
          </div>
          <div className="flex items-end gap-2">
            <Field label="Valid from" hint="shown to the AI with this source" className="flex-1">
              <Input type="date" value={validFrom} onChange={(e) => setValidFrom(e.target.value)} />
            </Field>
            <Button variant="outline" disabled={!validFrom || validFrom === (doc.effective_from ?? "")}
                    onClick={() => void run(`Valid from ${validFrom}`, () => kb.update(id, { effective_from: validFrom }))}>Save</Button>
          </div>
          {doc.purpose === "knowledge" && (
            <Field label="Kind" hint="decides how strongly it competes in search">
              <Select value={kind} onValueChange={(v) => void run("Kind changed", () => kb.update(id, { tags: { doc_type: v, auto: "" } }))}>
                <SelectTrigger className="w-full"><SelectValue placeholder="Worked out from its name" /></SelectTrigger>
                <SelectContent>
                  {kinds.map((k) => <SelectItem key={k.id} value={k.id}>{k.name}{k.weight < 1 && ` (weight ${k.weight})`}</SelectItem>)}
                </SelectContent>
              </Select>
            </Field>
          )}
          {doc.source && <p className="text-xs break-all text-muted-foreground">From {doc.source}</p>}
        </section>

        <section className="space-y-3">
          <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">New version</h3>
          <DropZone onFile={replace} compact>
            <span>Drop a new file here, or <span className="underline underline-offset-4">choose one</span></span>
            <span className="text-xs text-muted-foreground">The old version stays in use until the new one is indexed.</span>
          </DropZone>
          <div className="flex flex-wrap gap-2">
            {doc.purpose === "knowledge" && (
              <Button variant="outline" onClick={() => void run(`${doc.enabled ? "Disabled" : "Enabled"} ${doc.title}`, () => kb.update(id, { enabled: !doc.enabled }))}>
                {doc.enabled ? "Disable" : "Enable"}
              </Button>
            )}
            <Button variant="outline" onClick={() => void run("Re-indexing", () => kb.reindex(id))}><RefreshCw /> Re-index</Button>
            <Confirm title={`Delete "${doc.title}"?`} action="Delete"
                     text="It stops being used for answers at once. The files are kept for audit."
                     onConfirm={() => void act(`Deleted ${doc.title}`, () => kb.remove(id, false)).then(onClose)}
                     trigger={<Button variant="outline"><Trash2 /> Delete</Button>} />
            <Confirm title={`Permanently delete "${doc.title}"?`} action="Delete permanently"
                     text="Its files, versions and passages are removed. This cannot be undone."
                     onConfirm={() => void act(`Permanently deleted ${doc.title}`, () => kb.remove(id, true)).then(onClose)}
                     trigger={<Button variant="ghost" className="text-destructive hover:text-destructive">Delete permanently</Button>} />
          </div>
        </section>
      </div>

      {doc.purpose === "knowledge" && <Cleaning id={id} asIs={!!doc.versions[0]?.options?.as_is}
        onAsIs={(asIs) => void run(asIs ? "Reading the file again, without cleaning" : "Reading the file again, with cleaning", () => kb.reindex(id, asIs))} />}

      <section className="border-t px-6 py-4">
        <h3 className="mb-2 text-xs font-medium tracking-wide text-muted-foreground uppercase">Versions</h3>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Version</TableHead><TableHead>File</TableHead><TableHead>Status</TableHead>
              <TableHead className="text-right">Passages</TableHead><TableHead>Uploaded</TableHead><TableHead>Parser</TableHead><TableHead />
            </TableRow>
          </TableHeader>
          <TableBody>
            {doc.versions.map((v) => {
              const r = v.report as Record<string, unknown> | null;
              const sheets = v.options?.sheets;
              return (
                <TableRow key={v.version_no} className="align-top text-xs">
                  <TableCell>v{v.version_no}{v.version_no === doc.current_version && <span className="text-muted-foreground"> current</span>}</TableCell>
                  <TableCell className="whitespace-normal">{v.filename}<span className="text-muted-foreground"> · {size(v.size_bytes)}</span>
                    {sheets?.length ? <span className="text-muted-foreground"> · only {sheets.join(", ")}</span> : null}</TableCell>
                  <TableCell className="whitespace-normal">{v.status}{v.error && <span className="text-destructive"> · {v.error}</span>}</TableCell>
                  <TableCell className="text-right tabular-nums">{v.chunks}</TableCell>
                  <TableCell>{new Date(v.created_at).toLocaleString()}</TableCell>
                  <TableCell className="whitespace-normal">
                    {r ? (
                      <details>
                        <summary className="cursor-pointer">{String(r.parser ?? "report")}{r.total_ms != null && ` · ${String(r.total_ms)} ms`}</summary>
                        <pre className="mt-1 font-mono text-[11px] whitespace-pre-wrap text-muted-foreground">{JSON.stringify(r, null, 1)}</pre>
                      </details>
                    ) : "-"}
                  </TableCell>
                  <TableCell className="text-right">
                    {v.version_no !== doc.current_version && v.chunks > 0 && (
                      <Button size="sm" variant="link" className="h-auto p-0 text-xs" onClick={() => void run(`Rolled back to v${v.version_no}`, () => kb.activate(id, v.version_no))}>
                        Make current
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </section>

      <section className="border-t px-6 py-4">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h3 className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
            Passages <span className="normal-case tracking-normal">({shown.length}{filter && ` of ${chunks.length}`})</span>
          </h3>
          <Input className="ml-auto h-8 w-64" placeholder="Filter passages…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        </div>
        <div className="max-h-[32rem] space-y-2 overflow-y-auto pr-1">
          {shown.map((c) => (
            <div key={c.id} className="rounded-md border p-3 text-xs">
              <p className="mb-1.5 text-muted-foreground">#{c.ordinal} · {c.kind} · {c.word_count} words · {c.section_path}</p>
              <p className="leading-relaxed whitespace-pre-wrap">{c.text}</p>
            </div>
          ))}
          {shown.length === 0 && <p className="text-xs text-muted-foreground">No passages{filter && " match the filter"}.</p>}
        </div>
      </section>
    </Card>
  );
}
