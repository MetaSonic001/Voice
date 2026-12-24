"use client";

// One file with settings of its own: a title, a date, only some sheets, or stored without being searched.
import { Upload, X } from "lucide-react";
import { useState } from "react";

import { DropZone, Field, rejectReason, size } from "@/components/kb/parts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { kb } from "@/lib/api";

export function SingleFile({ onDone, onError }: { onDone: (msg: string) => void; onError: (msg: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("");
  const [purpose, setPurpose] = useState("knowledge");
  const [sheets, setSheets] = useState("");
  const [effective, setEffective] = useState("");
  const [busy, setBusy] = useState(false);
  const isSheet = !!file && /\.(xlsx|csv)$/i.test(file.name);

  function pick(f: File) {
    const why = rejectReason(f);
    if (why) return onError(why);
    setFile(f);
  }

  function reset() {
    setFile(null); setTitle(""); setCategory(""); setSheets(""); setEffective(""); setPurpose("knowledge");
  }

  async function upload() {
    if (!file) return;
    setBusy(true);
    try {
      const r = await kb.upload(file, { title, category, purpose, sheets: isSheet ? sheets : "", effective_from: effective });
      onDone(r.deduplicated ? `"${file.name}" is already in the knowledge base (same content), so nothing was added.`
                            : `Uploaded "${file.name}". It becomes searchable when its status says indexed.`);
      reset();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
      <div>
        {!file ? (
          <DropZone onFile={pick} compact>
            <span className="font-medium">Drop a file here</span>
            <span className="text-muted-foreground">or <span className="text-foreground underline underline-offset-4">choose a file</span></span>
          </DropZone>
        ) : (
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void upload(); }}>
            <div className="flex items-center gap-3 rounded-md border bg-muted/40 px-3 py-2 text-sm">
              <Badge variant="secondary" className="font-mono uppercase">{file.name.split(".").pop()}</Badge>
              <span className="min-w-0 flex-1 truncate font-medium" title={file.name}>{file.name}</span>
              <span className="text-xs text-muted-foreground">{size(file.size)}</span>
              <Button type="button" size="icon" variant="ghost" className="size-7" onClick={reset} disabled={busy} title="Choose another file"><X /></Button>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Title" hint="default: file name">
                <Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder={file.name.replace(/\.[^.]+$/, "")} />
              </Field>
              <Field label="Category" hint="optional">
                <Input value={category} onChange={(e) => setCategory(e.target.value)} placeholder="e.g. rates" />
              </Field>
              <Field label="Use">
                <Select value={purpose} onValueChange={setPurpose}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="knowledge">Use for answers</SelectItem>
                    <SelectItem value="data">Store only (never searched)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field label="Valid from" hint="optional">
                <Input type="date" value={effective} onChange={(e) => setEffective(e.target.value)} />
              </Field>
              {isSheet && (
                <Field label="Sheets to include" hint="comma-separated; empty = all" className="sm:col-span-2">
                  <Input value={sheets} onChange={(e) => setSheets(e.target.value)} placeholder="e.g. Acct Debit card Mapping" />
                </Field>
              )}
            </div>
            {purpose === "data" && (
              <p className="text-xs text-muted-foreground">Store only keeps the file (e.g. customer data) without ever making it searchable.</p>
            )}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" onClick={reset} disabled={busy}>Cancel</Button>
              <Button type="submit" disabled={busy}><Upload /> {busy ? "Uploading…" : "Upload"}</Button>
            </div>
          </form>
        )}
      </div>
  );
}
