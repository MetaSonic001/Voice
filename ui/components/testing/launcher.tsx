"use client";

// Start a run: pick a suite, set its options (from tests/suites.yaml, checked again by the brain), see what it costs.
// A paid run (live mode, or the voice engine test) asks for confirmation first. When this brain may not start runs
// (TEST_RUNNER=off: UAT and production), the sheet shows the command to run from a laptop instead.
import { Copy, Play } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { CostBadge } from "@/components/testing/bits";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetFooter, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { testing, type TsInfo, type TsOption, type TsRun } from "@/lib/api";

export type LaunchRequest = { suite: string; params?: Record<string, unknown> } | null;

const EMPTY = "__any__"; // Select items cannot have an empty value

function Field({ o, value, onChange }: { o: TsOption; value: unknown; onChange: (v: unknown) => void }) {
  const id = `opt-${o.key}`;
  if (o.type === "choice") {
    return (
      <div className="space-y-1.5">
        <Label htmlFor={id}>{o.label}</Label>
        <Select value={String(value ?? "") || EMPTY} onValueChange={(v) => onChange(v === EMPTY ? "" : v)}>
          <SelectTrigger id={id} className="w-full"><SelectValue /></SelectTrigger>
          <SelectContent>
            {(o.choices ?? []).map((c) => <SelectItem key={c || EMPTY} value={c || EMPTY}>{c || "All"}</SelectItem>)}
          </SelectContent>
        </Select>
      </div>
    );
  }
  if (o.type === "bool") {
    return (
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" className="size-4 accent-primary" checked={!!value} onChange={(e) => onChange(e.target.checked)} />
        {o.label}
      </label>
    );
  }
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{o.label}{o.type === "int" && o.min !== undefined ? ` (${o.min}–${o.max})` : ""}</Label>
      <Input id={id} type={o.type === "int" ? "number" : "text"} min={o.min} max={o.max} maxLength={300}
             value={String(value ?? "")} onChange={(e) => onChange(o.type === "int" ? Number(e.target.value) : e.target.value)} />
    </div>
  );
}

export function Launcher({ info, request, onClose, onStarted }: {
  info: TsInfo | null; request: LaunchRequest; onClose: () => void; onStarted: (run: TsRun) => void;
}) {
  const [suiteId, setSuiteId] = useState("");
  const [params, setParams] = useState<Record<string, unknown>>({});
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const suite = useMemo(() => info?.suites.find((s) => s.id === suiteId), [info, suiteId]);

  useEffect(() => {
    if (!request || !info) return;
    const s = info.suites.find((x) => x.id === request.suite) ?? info.suites[0];
    if (!s) return;
    setSuiteId(s.id);
    const defaults = Object.fromEntries((s.options ?? []).map((o) => [o.key, o.default ?? ""]));
    const given = Object.fromEntries(Object.entries(request.params ?? {}).filter(([k]) => k in defaults));
    setParams({ ...defaults, ...given });
  }, [request, info]);

  const pick = (id: string) => {
    const s = info?.suites.find((x) => x.id === id);
    setSuiteId(id);
    setParams(Object.fromEntries((s?.options ?? []).map((o) => [o.key, o.default ?? ""])));
  };

  const paid = suite?.cost === "live" || params.mode === "live";
  const off = info?.runner === "off";
  const cli = suite ? `python -m tests run ${suite.id}${Object.entries(params).filter(([k, v]) => {
    const o = suite.options?.find((x) => x.key === k);
    return v !== "" && v !== o?.default;
  }).map(([k, v]) => ` --set ${k}=${String(v).includes(" ") ? `"${v}"` : v}`).join("")}` : "";

  const start = async (confirmCost: boolean) => {
    if (!suite) return;
    setBusy(true);
    try {
      const run = await testing.start(suite.id, params, confirmCost);
      toast.success(`${suite.title} started`);
      onStarted(run);
      onClose();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
      setConfirm(false);
    }
  };

  return (
    <Sheet open={!!request} onOpenChange={(o) => !o && onClose()}>
      <SheetContent className="w-full gap-0 overflow-y-auto sm:max-w-md">
        <SheetHeader className="border-b">
          <SheetTitle>Run a test suite</SheetTitle>
          <SheetDescription>Results appear on this page as the run goes, and stay there.</SheetDescription>
        </SheetHeader>
        <div className="space-y-4 p-4">
          <div className="space-y-1.5">
            <Label htmlFor="suite">Suite</Label>
            <Select value={suiteId} onValueChange={pick}>
              <SelectTrigger id="suite" className="w-full"><SelectValue placeholder="Pick a suite" /></SelectTrigger>
              <SelectContent>
                {(info?.suites ?? []).map((s) => <SelectItem key={s.id} value={s.id}>{s.group} · {s.title}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          {suite && (
            <>
              <div className="space-y-2 rounded-md border p-3 text-sm">
                <CostBadge cost={suite.cost} />
                <p className="text-muted-foreground">{suite.what}</p>
              </div>
              {(suite.options ?? []).map((o) => (
                <Field key={o.key} o={o} value={params[o.key]} onChange={(v) => setParams((p) => ({ ...p, [o.key]: v }))} />
              ))}
              {paid && (
                <p className="rounded-md border border-warning/50 bg-warning/10 p-2 text-sm">
                  This run makes real calls to Bedrock{suite.id === "voice-engine" ? " and Sarvam (speech both ways)" : ""}.
                  {params.max_live_calls ? ` At most ${String(params.max_live_calls)} real LLM calls; answers already in the replay cache cost nothing.` : ""}
                  {" "}Run paid suites on the company laptop, not on the Groq free tier.
                </p>
              )}
              {off && (
                <div className="space-y-2 rounded-md border p-3 text-sm">
                  <p>This brain does not start tests (TEST_RUNNER=off). Run this from the repository root with the brain&apos;s Python; the result shows here:</p>
                  <pre className="overflow-x-auto rounded bg-muted p-2 font-mono text-xs">{cli}</pre>
                  <Button size="sm" variant="outline" onClick={() => { void navigator.clipboard?.writeText(cli); toast.success("Command copied"); }}>
                    <Copy className="size-4" /> Copy the command
                  </Button>
                </div>
              )}
            </>
          )}
        </div>
        <SheetFooter className="border-t">
          <Button disabled={!suite || off || busy} onClick={() => (paid ? setConfirm(true) : void start(false))}>
            <Play className="size-4" /> {busy ? "Starting…" : "Start the run"}
          </Button>
        </SheetFooter>
      </SheetContent>
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Start a paid run?</AlertDialogTitle>
            <AlertDialogDescription>
              {suite?.title} will make real calls{suite?.id === "voice-engine" ? " to Sarvam (speech) and Bedrock (answers) for every call and repeat" : " to Bedrock"}
              {params.max_live_calls ? `, at most ${String(params.max_live_calls)} LLM calls` : ""}. You can stop it at any time; what is done is kept.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={() => void start(true)}>Start the paid run</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Sheet>
  );
}
