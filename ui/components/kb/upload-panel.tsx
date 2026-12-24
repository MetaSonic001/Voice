"use client";

// Drop anything: files, a folder, a ZIP. They are only sent and checked here; nothing is added before a person starts it.
import { FileUp, FolderUp } from "lucide-react";
import { useRef, useState } from "react";

import { ACCEPT, Bar, count, MAX_ARCHIVE_MB, MAX_MB, rejectReason } from "@/components/kb/parts";
import { Button } from "@/components/ui/button";
import { kb } from "@/lib/api";
import { cn } from "@/lib/utils";

type Item = { file: File; path: string };

/** Every file under what was dropped, with its path. A browser lists a folder in pages, so it is asked until it is done. */
async function dropped(data: DataTransfer): Promise<Item[]> {
  const entries = [...data.items].map((i) => i.webkitGetAsEntry?.()).filter((e): e is FileSystemEntry => !!e);
  if (!entries.length) return [...data.files].map((file) => ({ file, path: file.name }));
  const out: Item[] = [];
  async function walk(e: FileSystemEntry): Promise<void> {
    if (e.isFile) {
      const file = await new Promise<File>((ok, no) => (e as FileSystemFileEntry).file(ok, no));
      out.push({ file, path: e.fullPath.replace(/^\//, "") });
      return;
    }
    const reader = (e as FileSystemDirectoryEntry).createReader();
    for (;;) {
      const page = await new Promise<FileSystemEntry[]>((ok, no) => reader.readEntries(ok, no));
      if (!page.length) break;
      for (const x of page) await walk(x);
    }
  }
  for (const e of entries) await walk(e);
  return out;
}

export function UploadPanel({ busy, onChecked, onError }: { busy: boolean; onChecked: (id: string) => void; onError: (msg: string) => void }) {
  const [over, setOver] = useState(false);
  const [sent, setSent] = useState<{ done: number; total: number } | null>(null);
  const files = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);

  async function send(all: Item[]) {
    // one file that is too big never stops the others: it is left out and named
    const tooBig = all.map((i) => rejectReason(i.file)).filter(Boolean);
    if (tooBig.length) onError(`Not sent: ${tooBig.slice(0, 5).join(" ")}${tooBig.length > 5 ? ` and ${tooBig.length - 5} more.` : ""}`);
    const items = all.filter((i) => !rejectReason(i.file));
    if (!items.length) return;
    setSent({ done: 0, total: items.length });
    try {
      const top = items[0].path.split("/")[0];
      const { id } = await kb.openUpload(items.length === 1 ? items[0].file.name : items.every((i) => i.path.startsWith(`${top}/`)) ? top : `${items.length} files`);
      // groups of up to 100 files or 20 MB
      for (let i = 0; i < items.length; ) {
        const group: Item[] = [];
        let bytes = 0;
        while (i < items.length && group.length < 100 && (!group.length || bytes + items[i].file.size < 20 * 1024 * 1024)) {
          bytes += items[i].file.size;
          group.push(items[i++]);
        }
        await kb.addFiles(id, group);
        setSent({ done: i, total: items.length });
      }
      await kb.checkUpload(id);
      onChecked(id);
    } catch (e) {
      onError(`The upload stopped: ${(e as Error).message}. Nothing was added; please try again.`);
    } finally {
      setSent(null);
    }
  }

  const picked = (list: FileList | null) => void send([...(list ?? [])].map((file) => ({ file, path: file.webkitRelativePath || file.name })));
  const off = busy || !!sent;
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); if (!off) setOver(true); }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false); }}
      onDrop={(e) => { e.preventDefault(); setOver(false); if (!off) dropped(e.dataTransfer).then(send, () => onError("The folder can't be read. Use “Choose a folder”, or a ZIP.")); }}
      className={cn("flex flex-col items-center gap-3 rounded-lg border-2 border-dashed px-4 py-8 text-center text-sm transition-colors",
                    over ? "border-primary bg-secondary" : "border-border", off && "opacity-70")}
    >
      {sent ? (
        <div className="w-full max-w-sm space-y-2">
          <p className="font-medium">Sending {count(sent.done)} of {count(sent.total)} {sent.total === 1 ? "file" : "files"}</p>
          <Bar share={sent.done / sent.total} label="Files sent" />
        </div>
      ) : (
        <>
          <p className="font-medium">Drop files, a folder or a ZIP here</p>
          <div className="flex flex-wrap justify-center gap-2">
            <Button size="sm" variant="outline" disabled={off} onClick={() => files.current?.click()}><FileUp /> Choose files</Button>
            <Button size="sm" variant="outline" disabled={off} onClick={() => folder.current?.click()}><FolderUp /> Choose a folder</Button>
          </div>
          <p className="max-w-md text-xs text-muted-foreground">
            {busy ? "Another upload has to be finished first, or the brain is not ready yet." : `PDF, Word, PowerPoint, Excel, CSV, web pages, text, Markdown, JSON, ready-made vectors. Up to ${MAX_MB} MB a file, ${MAX_ARCHIVE_MB} MB a ZIP. They are checked first; nothing is added until you start it.`}
          </p>
        </>
      )}
      <input ref={files} type="file" hidden multiple accept={`${ACCEPT},.zip,.npz`} onChange={(e) => { picked(e.target.files); e.target.value = ""; }} />
      <input ref={folder} type="file" hidden multiple {...{ webkitdirectory: "" }} onChange={(e) => { picked(e.target.files); e.target.value = ""; }} />
    </div>
  );
}
