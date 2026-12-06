"use client";

// The Test view of a journey: try the draft with a test caller (no LLM, actions simulated) and see exactly why each line
// was said; save the conversation as a test; run the saved tests with coverage; compare with the code (migration);
// and ask the AI reviewer for missing cases and tests.
import { Bot, CheckCircle2, ChevronDown, ChevronRight, FlaskConical, Play, RotateCcw, Save, Scale, Send, Trash2, XCircle } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { human } from "@/components/journeys/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  type DraftChanges, type Editor, type ReviewFinding, type Flow, type Parity, platform, type SavedTest, type SimTurn, type TestRun,
  type TraceStep,
} from "@/lib/api";
import { cn } from "@/lib/utils";

type Save = (c: DraftChanges, ok?: string) => Promise<boolean>;
type Turn = SimTurn & { reply?: string };

export function JourneyTest({ flow, editor, onSave }: { flow: Flow; editor: Editor; onSave: Save }) {
  return (
    <div className="space-y-4">
      <Simulator flow={flow} editor={editor} onSave={onSave} />
      <SavedTests flow={flow} editor={editor} onSave={onSave} />
      {flow.hook === "personal" && <CodeComparison flow={flow} />}
      <Reviewer flow={flow} onSave={onSave} />
    </div>
  );
}

function RequestForm({ flow, editor, value, onChange }: { flow: Flow; editor: Editor; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const fields = flow.hook === "custom" ? editor.capabilities.request.filter((f) => f.name === "question") : editor.capabilities.request;
  return (
    <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
      {fields.map((f) => (
        <label key={f.name} className="space-y-1 text-xs">
          <span className="text-muted-foreground">{f.label}</span>
          {f.values?.length ? (
            <Select value={value[f.name] || "_none"} onValueChange={(v) => onChange({ ...value, [f.name]: v === "_none" ? "" : v })}>
              <SelectTrigger size="sm" className="w-full"><SelectValue /></SelectTrigger>
              <SelectContent>{f.values.map((v) => <SelectItem key={v || "_"} value={v || "_none"}>{v || "(not said)"}</SelectItem>)}</SelectContent>
            </Select>
          ) : <Input value={value[f.name] ?? ""} onChange={(e) => onChange({ ...value, [f.name]: e.target.value })} className="h-8" />}
        </label>
      ))}
    </div>
  );
}

function Simulator({ flow, editor, onSave }: { flow: Flow; editor: Editor; onSave: Save }) {
  const [caller, setCaller] = useState(editor.demo_callers[0] ?? "9000000101");
  const [language, setLanguage] = useState("en");
  const [request, setRequest] = useState<Record<string, string>>(flow.hook === "personal" ? { topic: "balance" } : {});
  const [turns, setTurns] = useState<Turn[]>([]);
  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [testName, setTestName] = useState("");
  const [critical, setCritical] = useState(false);
  const waiting = turns.at(-1)?.run ?? null;

  async function go(first: boolean) {
    setBusy(true);
    try {
      const req = Object.fromEntries(Object.entries(request).filter(([, v]) => v !== "").map(([k, v]) => [k, k === "amount" ? Number(v) : v]));
      const out = await platform.simulate({ journey: flow.id, caller, language, request: first ? req : null, reply: first ? "" : reply,
                                            run: first ? null : waiting });
      if (out.error) toast.warning(out.error);
      else setTurns((t) => (first ? [out] : [...t, { ...out, reply }]));
      setReply("");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function saveTest() {
    const id = `t_${flow.id}_${testName.toLowerCase().replace(/[^a-z0-9]+/g, "_").slice(0, 40)}`.replace(/_+$/, "");
    const test: SavedTest = { id, name: testName.trim(), journey: flow.id, critical, caller, language,
      turns: turns.map((t, i) => ({ ...(i === 0 ? { request: t.request } : { reply: t.reply ?? "" }), expect: t.expect })) };
    if (await onSave({ tests: { [id]: test } }, "Saved as a test. It runs before every publish.")) setTestName("");
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><FlaskConical className="size-4" /> Try it</CardTitle>
        <CardDescription>
          Runs the draft as it is now, with a test customer from the demo bank. No AI is used: you give the request as the
          agent would understand it. Card changes are simulated. Each line shows why it was said.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <Select value={caller} onValueChange={setCaller}>
            <SelectTrigger size="sm" className="w-full sm:w-44"><SelectValue /></SelectTrigger>
            <SelectContent>{editor.demo_callers.map((c) => <SelectItem key={c} value={c}>Caller {c}</SelectItem>)}</SelectContent>
          </Select>
          <Select value={language} onValueChange={setLanguage}>
            <SelectTrigger size="sm" className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>{editor.languages.filter((l) => l.spoken).map((l) => <SelectItem key={l.code} value={l.code}>{l.name}</SelectItem>)}</SelectContent>
          </Select>
          {turns.length > 0 && <Button size="sm" variant="ghost" onClick={() => setTurns([])}><RotateCcw /> Start again</Button>}
        </div>
        {turns.length === 0 && (
          <>
            <RequestForm flow={flow} editor={editor} value={request} onChange={setRequest} />
            <Button size="sm" disabled={busy} onClick={() => void go(true)}><Play /> Run</Button>
          </>
        )}
        {turns.map((t, i) => <TurnView key={i} turn={t} index={i} editor={editor} />)}
        {waiting && (
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void go(false); }}>
            <Input value={reply} onChange={(e) => setReply(e.target.value)} placeholder="What the caller says back (e.g. yes, temporarily)" />
            <Button type="submit" size="sm" disabled={busy || !reply.trim()}><Send /> Reply</Button>
          </form>
        )}
        {turns.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 border-t pt-3">
            <Input value={testName} onChange={(e) => setTestName(e.target.value)} placeholder="Name this conversation to save it as a test"
                   className="h-8 min-w-0 flex-1 basis-56" />
            <label className="flex items-center gap-1.5 text-xs"><input type="checkbox" checked={critical} onChange={(e) => setCritical(e.target.checked)} /> Critical (blocks publishing when it fails)</label>
            <Button size="sm" variant="outline" disabled={testName.trim().length < 3} onClick={() => void saveTest()}><Save /> Save as test</Button>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function TurnView({ turn, index, editor }: { turn: Turn; index: number; editor: Editor }) {
  const [open, setOpen] = useState(index === 0);
  return (
    <div className="space-y-2 rounded-md border p-3 text-sm">
      {turn.reply && <p className="text-right"><span className="inline-block max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-3 py-1.5 text-primary-foreground break-words">{turn.reply}</span></p>}
      {turn.said.map((s, i) => <p key={i} className="max-w-[90%] rounded-2xl rounded-bl-sm border bg-card px-3 py-1.5 break-words">{s}</p>)}
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <Badge variant="secondary">{human(turn.outcome)}</Badge>
        {turn.handover && <Badge variant="outline">Hand over: {editor.team_names[turn.handover.department] ?? turn.handover.department}</Badge>}
        {turn.handed_back && <Badge variant="outline">Handed back to the code</Badge>}
        {turn.capabilities.map((c) => <Badge key={c} variant="outline">Used {c}</Badge>)}
        {turn.disclosed.length > 0 && <span className="text-muted-foreground">Disclosed: {turn.disclosed.join(", ")}</span>}
        <Button size="sm" variant="link" className="ml-auto h-auto p-0 text-xs" onClick={() => setOpen((v) => !v)}>
          {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />} Why
        </Button>
      </div>
      {open && <TraceView trace={turn.trace} editor={editor} />}
    </div>
  );
}

export function TraceView({ trace, editor }: { trace: TraceStep[]; editor: Editor }) {
  return (
    <ol className="space-y-1 border-l pl-3 text-xs">
      {trace.map((t, i) => (
        <li key={i} className="break-words">
          <a href={`#step-${t.step}`} className="font-medium hover:underline">{t.label || t.step}</a>
          <span className="text-muted-foreground"> · {t.type}</span>
          {t.rule && <span> → rule: <b>{t.rule}</b></span>}
          {t.capability && <span> → {t.capability}: <code>{String(t.status ?? "")}</code></span>}
          {t.response && <span> → said <i>{editor.messages[t.response]?.name ?? t.response}</i>{t.local_variation ? " (local wording)" : ""}</span>}
          {t.reply && <span> ← caller: “{t.reply}”</span>}
          {t.waits_for && <span> (waits for {t.waits_for === "yes_no" ? "yes or no" : "a choice"})</span>}
          {t.items !== undefined && <span> ({t.items} items)</span>}
        </li>
      ))}
    </ol>
  );
}

function SavedTests({ flow, editor, onSave }: { flow: Flow; editor: Editor; onSave: Save }) {
  const tests = Object.values(editor.tests).filter((t) => t.journey === flow.id);
  const [run, setRun] = useState<TestRun | null>(null);
  const [busy, setBusy] = useState(false);
  async function runAll() {
    setBusy(true);
    try { setRun(await platform.runTests(flow.id)); } catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
  }
  const cov = run?.coverage[flow.id];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Saved tests ({tests.length})</CardTitle>
        <CardDescription>All tests run before every publish; a critical one that fails blocks it. They check what happened (outcome,
          sentences used, data disclosed, bank actions) more than exact wording.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <Button size="sm" disabled={busy || !tests.length} onClick={() => void runAll()}><Play /> Run this journey&apos;s tests</Button>
        {cov && (
          <div className="grid gap-2 text-xs sm:grid-cols-3">
            <Metric label="Steps reached" v={cov.steps} /><Metric label="Rules that fired" v={cov.rules} /><Metric label="Responses said" v={cov.responses} />
            {cov.untested_rules.length > 0 && <p className="sm:col-span-3 break-words text-muted-foreground">Never tested: {cov.untested_rules.join(" · ")}</p>}
          </div>
        )}
        <ul className="divide-y rounded-md border text-sm">
          {tests.map((t) => {
            const r = run?.results.find((x) => x.id === t.id);
            return (
              <li key={t.id} className="space-y-1 p-2">
                <div className="flex flex-wrap items-center gap-2">
                  {r ? (r.passed ? <CheckCircle2 className="size-4 text-success" /> : <XCircle className="size-4 text-destructive" />) : null}
                  <span className="min-w-0 flex-1 break-words">{t.name}</span>
                  {t.critical && <Badge variant="outline">Critical</Badge>}
                  <span className="text-xs text-muted-foreground">{t.turns.length} turn{t.turns.length === 1 ? "" : "s"} · caller {t.caller} · {t.language}</span>
                  <Button size="icon" variant="ghost" className="size-7" title="Delete test" onClick={() => void onSave({ tests: { [t.id]: null } }, "Test removed.")}><Trash2 /></Button>
                </div>
                {r && !r.passed && (
                  <ul className="ml-6 list-disc text-xs text-destructive">
                    {[...r.problems, ...r.turns.flatMap((x, i) => x.problems.map((p) => `Turn ${i + 1}: ${p}`))].map((p, i) => <li key={i} className="break-words">{p}</li>)}
                  </ul>
                )}
              </li>
            );
          })}
          {!tests.length && <li className="p-3 text-xs text-muted-foreground">No tests yet: try the journey above and save the conversation.</li>}
        </ul>
      </CardContent>
    </Card>
  );
}

function Metric({ label, v }: { label: string; v: [number, number] }) {
  const pct = v[1] ? Math.round((v[0] / v[1]) * 100) : 0;
  return (
    <div className="rounded-md border p-2">
      <p className="text-muted-foreground">{label}</p>
      <p className={cn("text-base font-medium", pct === 100 ? "text-success" : pct < 60 ? "text-warning" : "")}>{v[0]} / {v[1]}</p>
    </div>
  );
}

function CodeComparison({ flow }: { flow: Flow }) {
  const [result, setResult] = useState<Parity | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Scale className="size-4" /> Compare with the code</CardTitle>
        <CardDescription>Runs this journey and the code-managed answer on every test caller, several requests and every language, and
          lists any difference in wording, outcome or data disclosed. Do this before switching to “compare on calls” or “live”.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <Button size="sm" variant="outline" disabled={busy} onClick={async () => {
          setBusy(true);
          try { setResult(await platform.parity(flow.id)); } catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
        }}><Scale /> Compare</Button>
        {result && (
          <>
            <p>{result.same} of {result.checked} cases match{result.handed_back ? ` (${result.handed_back} handed back to the code on purpose)` : ""}.
              {result.differences.length === 0 && result.checked > 0 && <span className="text-success"> No differences.</span>}</p>
            {result.differences.map((d, i) => (
              <div key={i} className="space-y-1 rounded-md border border-warning/50 p-2 text-xs break-words">
                <p className="font-medium">Caller {d.caller} · {JSON.stringify(d.request)} · {d.language}</p>
                {d.error ? <p className="text-destructive">{d.error}</p> : (
                  <>
                    <p><span className="text-muted-foreground">Code:</span> {d.code?.sentences.join(" ")}</p>
                    <p><span className="text-muted-foreground">Journey:</span> {d.flow?.sentences.join(" ")}</p>
                  </>
                )}
              </div>
            ))}
          </>
        )}
      </CardContent>
    </Card>
  );
}

function Reviewer({ flow, onSave }: { flow: Flow; onSave: Save }) {
  const [result, setResult] = useState<{ summary: string; findings: ReviewFinding[] } | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Bot className="size-4" /> AI review</CardTitle>
        <CardDescription>Looks for situations the journey doesn&apos;t handle, paths no test covers, wording a caller may misunderstand
          and decisions the bank hasn&apos;t made yet. It only suggests: you decide. One AI call.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <Button size="sm" variant="outline" disabled={busy} onClick={async () => {
          setBusy(true);
          try { setResult(await platform.review(flow.id)); } catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
        }}><Bot /> {busy ? "Reviewing…" : "Review this journey"}</Button>
        {result && <p className="text-muted-foreground">{result.summary}</p>}
        {result?.findings.map((f, i) => (
          <div key={i} className="space-y-1 rounded-md border p-2">
            <p className="flex flex-wrap items-center gap-1.5 text-xs">
              <Badge variant={f.severity === "high" ? "destructive" : "outline"}>{f.severity}</Badge>
              <Badge variant="secondary">{human(f.kind)}</Badge>
              {f.step && <a className="underline" href={`#step-${f.step}`}>{f.step}</a>}
            </p>
            <p className="break-words">{f.text}</p>
            {f.test ? (
              <Button size="sm" variant="outline" onClick={() => void onSave({ tests: { [f.test!.id]: f.test! } }, "Test added. Run it to see if the journey passes.")}>
                <Save /> Add this test
              </Button>
            ) : f.suggestion && <p className="text-xs break-words text-muted-foreground">Suggestion: {f.suggestion}</p>}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
