"use client";

// Small pieces the knowledge base page shares.
import { type ReactNode, useRef, useState } from "react";

import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";

export const ACCEPT = ".pdf,.docx,.pptx,.xlsx,.csv,.tsv,.md,.txt,.html,.htm,.json,.jsonl";
export const MAX_MB = 100;
export const MAX_ARCHIVE_MB = 500; // a ZIP or a vector file
export type Act = (label: string, fn: () => Promise<unknown>) => Promise<void>;

export function size(bytes: number) {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export const count = (n: number) => n.toLocaleString("en-IN");

/** "about 9 h", "about 25 min": an estimate, so never to the second. */
export function about(seconds: number) {
  if (seconds < 60) return "under a minute";
  if (seconds < 5400) return `about ${Math.round(seconds / 60)} min`;
  const h = seconds / 3600;
  return `about ${h < 10 ? Math.round(h * 2) / 2 : Math.round(h)} h`;
}

/** Why a file can't be uploaded, or "" if it can. */
export function rejectReason(f: File) {
  const limit = /\.(zip|npz)$/i.test(f.name) ? MAX_ARCHIVE_MB : MAX_MB;
  return f.size > limit * 1024 * 1024 ? `"${f.name}" is ${size(f.size)}; the limit is ${limit} MB.` : "";
}

export function Bar({ share, label }: { share: number; label: string }) {
  const percent = Math.round(Math.min(1, Math.max(0, share)) * 100);
  return (
    <div role="progressbar" aria-label={label} aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100} className="h-2 overflow-hidden rounded-full bg-muted">
      <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${percent}%` }} />
    </div>
  );
}

export function Stat({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="text-right">
      <dt className="sr-only">{label}</dt>
      <dd className="text-2xl font-semibold tabular-nums leading-tight">{value}</dd>
      <dd className="text-xs text-muted-foreground" aria-hidden>{label}</dd>
    </div>
  );
}

/** A dashed box you can drop a file on, or click (or press Enter) to choose one. */
export function DropZone({ onFile, compact = false, children }: { onFile: (f: File) => void; compact?: boolean; children: ReactNode }) {
  const [over, setOver] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return (
    <div
      role="button" tabIndex={0}
      onClick={() => input.current?.click()}
      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.current?.click(); } }}
      onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; setOver(true); }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setOver(false); }}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f); }}
      className={cn(
        "flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed text-center text-sm transition-colors",
        "outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50",
        compact ? "gap-1 px-4 py-4" : "gap-2 px-4 py-10",
        over ? "border-primary bg-secondary" : "border-border hover:border-primary/40 hover:bg-muted/50",
      )}
    >
      {children}
      <input ref={input} type="file" hidden accept={ACCEPT}
             onChange={(e) => { const f = e.target.files?.[0]; if (f) onFile(f); e.target.value = ""; }} />
    </div>
  );
}

export function Field({ label, hint, children, className }: { label: string; hint?: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <Label className="text-xs font-normal text-muted-foreground">{label}{hint && <span className="opacity-70"> ({hint})</span>}</Label>
      {children}
    </div>
  );
}

export function Confirm({ trigger, title, text, action, onConfirm }: { trigger: ReactNode; title: string; text: string; action: string; onConfirm: () => void }) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>{trigger}</AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{text}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm} className="bg-destructive text-white hover:bg-destructive/90">{action}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
