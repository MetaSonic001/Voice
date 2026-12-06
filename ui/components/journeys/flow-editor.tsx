"use client";

// The Flow view of an authored journey: every step as a card the product manager edits, with branch rules as a
// readable "when ... then go to ..." table. The same definition runs in tests and in calls (ADR 0035). Edits stay in this
// view until Save; the brain checks the flow on every save and shows problems on the step they belong to.
import { ArrowDown, ArrowUp, CircleAlert, GitBranch, Plus, Save, Trash2, Undo2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { human, Problems } from "@/components/journeys/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import type { Cond, DraftChanges, Editor, FieldSpec, Flow, FlowStep } from "@/lib/api";
import { cn } from "@/lib/utils";

export const STEP_TYPES: { type: FlowStep["type"]; label: string; about: string }[] = [
  { type: "say", label: "Say", about: "Say a response (blanks filled from fields)." },
  { type: "ask", label: "Ask", about: "Ask a question and wait: yes / no, or a choice." },
  { type: "use", label: "Use a capability", about: "Get or change something at the bank." },
  { type: "branch", label: "Decide", about: "Rules: when ... go to ... (the first that matches wins)." },
  { type: "each", label: "For each", about: "Run a few steps once per item of a list." },
  { type: "handover", label: "Hand over", about: "Pass the caller to a team." },
  { type: "goto", label: "Go to a journey", about: "Continue in another journey." },
  { type: "end", label: "End", about: "Finish, with an outcome." },
  { type: "legacy", label: "Let the code handle it", about: "While migrating: the code-managed journey answers this case." },
];
const OUTCOMES = ["answered", "clarify", "cancelled", "confirm", "action_done", "action_failed", "handoff"];
const OP_LABEL: Record<string, string> = {
  is: "is", is_not: "is not", gt: "more than", gte: "at least", lt: "less than", lte: "at most", exists: "is known",
  missing: "is not known", is_true: "is yes", is_false: "is no", in: "is one of", contains: "contains", empty: "is empty",
  not_empty: "has items", count_is: "count is", count_gt: "count more than",
};
const NO_VALUE = new Set(["exists", "missing", "is_true", "is_false", "empty", "not_empty"]);
const FINISH = "__finish__";

export type FieldOption = { path: string; label: string; kind: string; operators: string[]; values?: string[]; group: string };

/** Every field a flow can read, for the pickers: request, caller, capability outputs, loop items, answers. */
export function flowFields(flow: Flow, editor: Editor): FieldOption[] {
  const cat = editor.capabilities;
  const out: FieldOption[] = [];
  const add = (prefix: string, specs: FieldSpec[], group: string, labelPrefix = "") => {
    for (const f of specs) {
      out.push({ path: `${prefix}.${f.name}`, label: `${labelPrefix}${f.label}`, kind: f.kind, operators: f.operators, values: f.values, group });
      if (f.kind === "object" && f.fields) add(`${prefix}.${f.name}`, f.fields, group, `${labelPrefix}${f.label} › `);
    }
  };
  add("request", cat.request, "What the caller asked");
  add("caller", cat.caller, "The caller");
  const listItems: Record<string, FieldSpec[]> = {};
  for (const s of Object.values(flow.steps)) {
    if (s.type === "use" && s.save_as && s.capability) {
      const cap = cat.capabilities.find((c) => c.id === s.capability);
      if (cap) {
        add(s.save_as, cap.outputs, `${cap.name} (${s.save_as})`);
        for (const o of cap.outputs) if (o.kind === "list" && o.fields) listItems[`${s.save_as}.${o.name}`] = o.fields;
      }
    }
    if (s.type === "ask" && s.save_as) {
      out.push({ path: `${s.save_as}.answer`, label: `Answer to "${s.label}"`, kind: "status", operators: ["is", "is_not", "in"],
                 values: s.choices?.map((c) => c.id) ?? ["yes", "no"], group: "Answers" });
    }
  }
  for (const s of Object.values(flow.steps)) {
    if (s.type === "each" && s.as && s.list && listItems[s.list]) add(s.as, listItems[s.list], `Each ${s.as}`);
  }
  return out;
}

export function FlowEditor({ flow, editor, onSave }: { flow: Flow; editor: Editor; onSave: (c: DraftChanges, ok?: string) => Promise<boolean> }) {
  const [draft, setDraft] = useState<Flow>(flow);
  const [newType, setNewType] = useState<FlowStep["type"]>("say");
  useEffect(() => setDraft(flow), [flow]);
  const dirty = JSON.stringify(stripMeta(draft)) !== JSON.stringify(stripMeta(flow));
  const fields = useMemo(() => flowFields(draft, editor), [draft, editor]);
  const order = draft.order.filter((id) => draft.steps[id]);
  const problemsFor = (sid: string) => (flow.problems ?? []).filter((p) => p.step === sid);

  const setStep = (sid: string, patch: Partial<FlowStep>) =>
    setDraft((d) => ({ ...d, steps: { ...d.steps, [sid]: { ...d.steps[sid], ...patch } } }));
  const incoming = (sid: string) => order.filter((id) => targets(draft.steps[id]).includes(sid));

  function addStep() {
    const base = newType.replace(/[^a-z]/g, "");
    let id = base;
    for (let n = 2; draft.steps[id]; n++) id = `${base}_${n}`;
    const step: FlowStep = { id, type: newType, label: STEP_TYPES.find((t) => t.type === newType)?.label ?? newType, next: null,
      ...(newType === "branch" ? { rules: [], else: null } : {}), ...(newType === "end" ? { outcome: "answered" } : {}),
      ...(newType === "ask" ? { expect: "yes_no", on: {} } : {}), ...(newType === "handover" ? { department: "general", ask_first: true } : {}) };
    setDraft((d) => ({ ...d, steps: { ...d.steps, [id]: step }, order: [...d.order, id], start: d.start || id }));
  }
  function remove(sid: string) {
    setDraft((d) => {
      const steps = { ...d.steps };
      delete steps[sid];
      return { ...d, steps, order: d.order.filter((x) => x !== sid), start: d.start === sid ? "" : d.start };
    });
  }
  function move(sid: string, by: -1 | 1) {
    setDraft((d) => {
      const o = [...d.order];
      const i = o.indexOf(sid);
      const j = i + by;
      if (i < 0 || j < 0 || j >= o.length) return d;
      [o[i], o[j]] = [o[j], o[i]];
      return { ...d, order: o };
    });
  }

  return (
    <div className="space-y-3">
      <Card className="py-3">
        <CardContent className="flex flex-wrap items-center gap-2 px-4 text-sm">
          <span className="text-muted-foreground">Starts at</span>
          <StepPicker value={draft.start} steps={order} flow={draft} onChange={(v) => setDraft({ ...draft, start: v ?? "" })} />
          <span className="ml-auto flex flex-wrap gap-2">
            {dirty && <Button size="sm" variant="ghost" onClick={() => setDraft(flow)}><Undo2 /> Cancel</Button>}
            <Button size="sm" disabled={!dirty} onClick={() => void onSave({ flows: { [flow.id]: stripMeta(draft) as Flow } }, "Journey saved to the draft.")}>
              <Save /> Save flow
            </Button>
          </span>
          {dirty && <p className="w-full text-xs text-warning">Unsaved changes: the checks below are for the saved version.</p>}
        </CardContent>
      </Card>
      <Problems items={(flow.problems ?? []).filter((p) => !p.step)} />
      {order.map((sid, i) => (
        <StepCard key={sid} step={draft.steps[sid]} flow={draft} editor={editor} fields={fields} isStart={draft.start === sid}
                  problems={problemsFor(sid)} incoming={incoming(sid)} onChange={(patch) => setStep(sid, patch)}
                  onRemove={() => remove(sid)} onMove={(by) => move(sid, by)} first={i === 0} last={i === order.length - 1} />
      ))}
      <Card className="border-dashed py-3">
        <CardContent className="flex flex-wrap items-center gap-2 px-4">
          <Select value={newType} onValueChange={(v) => setNewType(v as FlowStep["type"])}>
            <SelectTrigger className="w-full sm:w-56"><SelectValue /></SelectTrigger>
            <SelectContent>{STEP_TYPES.map((t) => <SelectItem key={t.type} value={t.type}>{t.label}</SelectItem>)}</SelectContent>
          </Select>
          <Button variant="outline" onClick={addStep}><Plus /> Add step</Button>
          <span className="text-xs text-muted-foreground">{STEP_TYPES.find((t) => t.type === newType)?.about}</span>
        </CardContent>
      </Card>
    </div>
  );
}

function stripMeta(f: Flow): Omit<Flow, "problems" | "rules" | "uses" | "needs_verification" | "changed" | "is_new"> {
  const { problems: _p, rules: _r, uses: _u, needs_verification: _n, changed: _c, is_new: _i, ...rest } = f;
  return rest;
}

export function targets(s: FlowStep): string[] {
  const out = [s.next ?? "", s.do ?? "", s.else ?? "", ...(s.rules ?? []).map((r) => r.next ?? ""), ...Object.values(s.on ?? {})];
  return out.filter(Boolean);
}

function StepPicker({ value, steps, flow, onChange, finish = false }: {
  value: string | null | undefined; steps: string[]; flow: Flow; onChange: (v: string | null) => void; finish?: boolean;
}) {
  return (
    <Select value={value || (finish ? FINISH : "")} onValueChange={(v) => onChange(v === FINISH ? null : v)}>
      <SelectTrigger size="sm" className="w-full min-w-0 sm:w-56"><SelectValue placeholder="Pick a step" /></SelectTrigger>
      <SelectContent>
        {finish && <SelectItem value={FINISH}>Finish here</SelectItem>}
        {steps.map((id) => <SelectItem key={id} value={id}>{flow.steps[id]?.label || id} <span className="text-muted-foreground">({id})</span></SelectItem>)}
      </SelectContent>
    </Select>
  );
}

function FieldPicker({ value, fields, onChange, kinds, allowPhrases, editor }: {
  value: string | undefined; fields: FieldOption[]; onChange: (v: string) => void; kinds?: string[]; allowPhrases?: boolean; editor?: Editor;
}) {
  const shown = kinds ? fields.filter((f) => kinds.includes(f.kind)) : fields;
  const groups = [...new Set(shown.map((f) => f.group))];
  return (
    <Select value={value || ""} onValueChange={onChange}>
      <SelectTrigger size="sm" className="w-full min-w-0 sm:w-64"><SelectValue placeholder="Pick a field" /></SelectTrigger>
      <SelectContent>
        {groups.map((g) => (
          <SelectGroup key={g}>
            <SelectLabel>{g}</SelectLabel>
            {shown.filter((f) => f.group === g).map((f) => <SelectItem key={f.path} value={f.path}>{f.label}</SelectItem>)}
          </SelectGroup>
        ))}
        {allowPhrases && editor && (
          <SelectGroup>
            <SelectLabel>Phrases</SelectLabel>
            {Object.values(editor.phrases).map((p) => <SelectItem key={p.id} value={`phrase:${p.id}`}>{p.name}</SelectItem>)}
          </SelectGroup>
        )}
      </SelectContent>
    </Select>
  );
}

/** A response picker with a search box: 300+ sentences don't fit a plain list. */
function ResponsePicker({ value, editor, onChange }: { value?: string; editor: Editor; onChange: (v: string) => void }) {
  const [q, setQ] = useState("");
  const all = Object.entries(editor.messages).filter(([, m]) => !m.locked);
  const hits = all.filter(([id, m]) => !q || `${id} ${m.name} ${m.text.en ?? ""}`.toLowerCase().includes(q.toLowerCase())).slice(0, 40);
  const current = value ? editor.messages[value] : undefined;
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap gap-2">
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a response" className="h-8 w-full sm:w-56" />
        <Select value={value || ""} onValueChange={onChange}>
          <SelectTrigger size="sm" className="w-full min-w-0 sm:w-72"><SelectValue placeholder="Pick a response" /></SelectTrigger>
          <SelectContent>
            {value && !hits.some(([id]) => id === value) && <SelectItem value={value}>{current?.name ?? value}</SelectItem>}
            {hits.map(([id, m]) => <SelectItem key={id} value={id}>{m.name} <span className="text-muted-foreground">({id})</span></SelectItem>)}
          </SelectContent>
        </Select>
      </div>
      {current && <p className="rounded-md bg-muted/60 p-2 text-xs break-words">{String(current.text.en ?? "")}</p>}
    </div>
  );
}

function StepCard({ step, flow, editor, fields, isStart, problems, incoming, onChange, onRemove, onMove, first, last }: {
  step: FlowStep; flow: Flow; editor: Editor; fields: FieldOption[]; isStart: boolean; problems: Flow["problems"];
  incoming: string[]; onChange: (p: Partial<FlowStep>) => void; onRemove: () => void; onMove: (by: -1 | 1) => void;
  first: boolean; last: boolean;
}) {
  const steps = flow.order.filter((id) => flow.steps[id] && id !== step.id);
  const allSteps = flow.order.filter((id) => flow.steps[id]);
  const kind = STEP_TYPES.find((t) => t.type === step.type);
  const errors = (problems ?? []).filter((p) => p.level === "error").length;
  return (
    <Card id={`step-${step.id}`} className={cn("gap-3 py-4", errors ? "border-destructive/60" : "")}>
      <CardContent className="space-y-3 px-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary">{kind?.label ?? step.type}</Badge>
          {isStart && <Badge variant="outline">Start</Badge>}
          <Input value={step.label} onChange={(e) => onChange({ label: e.target.value })} className="h-8 min-w-0 flex-1 basis-56"
                 aria-label="What this step does" />
          <code className="text-[11px] text-muted-foreground">{step.id}</code>
          <span className="flex">
            <Button size="icon" variant="ghost" className="size-7" disabled={first} onClick={() => onMove(-1)} title="Move up"><ArrowUp /></Button>
            <Button size="icon" variant="ghost" className="size-7" disabled={last} onClick={() => onMove(1)} title="Move down"><ArrowDown /></Button>
            <Button size="icon" variant="ghost" className="size-7" disabled={incoming.length > 0 || isStart} onClick={onRemove}
                    title={incoming.length || isStart ? `Other steps lead here (${incoming.join(", ") || "start"}): change them first` : "Remove step"}>
              <Trash2 />
            </Button>
          </span>
        </div>
        {incoming.length > 0 && <p className="text-[11px] text-muted-foreground">Reached from: {incoming.map((id) => flow.steps[id]?.label || id).join(" · ")}</p>}

        {(step.type === "say" || step.type === "ask") && (
          <SaysEditor step={step} editor={editor} fields={fields} onChange={onChange} />
        )}
        {step.type === "ask" && <AskEditor step={step} steps={steps} flow={flow} editor={editor} onChange={onChange} />}
        {step.type === "use" && <UseEditor step={step} editor={editor} fields={fields} onChange={onChange} />}
        {step.type === "branch" && <BranchEditor step={step} steps={steps} flow={flow} fields={fields} onChange={onChange} />}
        {step.type === "each" && (
          <div className="grid gap-2 sm:grid-cols-[auto_1fr] sm:items-center">
            <span className="text-xs text-muted-foreground">For each item of</span>
            <FieldPicker value={step.list} fields={fields} kinds={["list"]} onChange={(v) => onChange({ list: v })} />
            <span className="text-xs text-muted-foreground">Call one item</span>
            <Input value={step.as ?? ""} onChange={(e) => onChange({ as: e.target.value.replace(/[^a-z_]/g, "") })} className="h-8 sm:w-40" />
            <span className="text-xs text-muted-foreground">Run from</span>
            <StepPicker value={step.do} steps={steps} flow={flow} onChange={(v) => onChange({ do: v ?? undefined })} />
          </div>
        )}
        {step.type === "handover" && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Select value={step.department ?? "general"} onValueChange={(v) => onChange({ department: v })}>
              <SelectTrigger size="sm" className="w-full sm:w-56"><SelectValue /></SelectTrigger>
              <SelectContent>{Object.entries(editor.team_names).map(([k, n]) => <SelectItem key={k} value={k}>{n}</SelectItem>)}</SelectContent>
            </Select>
            <label className="flex items-center gap-2"><input type="checkbox" checked={step.ask_first !== false}
              onChange={(e) => onChange({ ask_first: e.target.checked })} /> Ask the caller first</label>
            <Input value={step.reason ?? ""} onChange={(e) => onChange({ reason: e.target.value })} placeholder="Why (the team sees this)"
                   className="h-8 min-w-0 flex-1 basis-56" />
          </div>
        )}
        {step.type === "goto" && (
          <Select value={step.journey ?? ""} onValueChange={(v) => onChange({ journey: v })}>
            <SelectTrigger size="sm" className="w-full sm:w-64"><SelectValue placeholder="Pick a journey" /></SelectTrigger>
            <SelectContent>{Object.values(editor.flows).filter((f) => f.id !== flow.id).map((f) => <SelectItem key={f.id} value={f.id}>{f.name}</SelectItem>)}</SelectContent>
          </Select>
        )}
        {step.type === "end" && (
          <Select value={step.outcome ?? "answered"} onValueChange={(v) => onChange({ outcome: v })}>
            <SelectTrigger size="sm" className="w-full sm:w-48"><SelectValue /></SelectTrigger>
            <SelectContent>{OUTCOMES.map((o) => <SelectItem key={o} value={o}>{human(o)}</SelectItem>)}</SelectContent>
          </Select>
        )}
        {step.type === "legacy" && <p className="text-xs text-muted-foreground">The code-managed journey answers this case, exactly as today.</p>}

        {["say", "use", "each"].includes(step.type) && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-muted-foreground">Then</span>
            <StepPicker value={step.next} steps={allSteps.filter((id) => id !== step.id)} flow={flow} finish
                        onChange={(v) => onChange({ next: v })} />
          </div>
        )}
        <Problems items={problems ?? []} />
      </CardContent>
    </Card>
  );
}

function SaysEditor({ step, editor, fields, onChange }: { step: FlowStep; editor: Editor; fields: FieldOption[]; onChange: (p: Partial<FlowStep>) => void }) {
  const [local, setLocal] = useState(Boolean(step.override));
  const fromCode = Boolean(step.field);
  const msg = step.response ? editor.messages[step.response] : undefined;
  const blanks = (msg?.placeholders ?? []).filter((p) => p !== "Acct");
  const shared = step.response ? (editor.usage[step.response] ?? []).length : 0;
  return (
    <div className="space-y-2">
      {step.type === "say" && (
        <label className="flex items-center gap-2 text-xs">
          <input type="checkbox" checked={fromCode} onChange={(e) => onChange(e.target.checked ? { field: "", response: undefined } : { field: undefined })} />
          Say a sentence a capability worded (code-managed wording)
        </label>
      )}
      {fromCode ? (
        <FieldPicker value={step.field} fields={fields} kinds={["sentence"]} onChange={(v) => onChange({ field: v })} />
      ) : (
        <>
          <ResponsePicker value={step.response} editor={editor} onChange={(v) => onChange({ response: v, values: {} })} />
          {shared > 1 && <p className="text-[11px] text-warning">Shared: used in {shared} places. Editing its wording changes all of them; use a local variation for this step only.</p>}
          {blanks.map((b) => (
            <div key={b} className="flex flex-wrap items-center gap-2 text-xs">
              <code className="rounded bg-muted px-1">{`{${b}}`}</code>
              <span className="text-muted-foreground">is filled with</span>
              <FieldPicker value={step.values?.[b]} fields={fields} allowPhrases editor={editor}
                           onChange={(v) => onChange({ values: { ...(step.values ?? {}), [b]: v } })} />
            </div>
          ))}
          <label className="flex items-center gap-2 text-xs">
            <input type="checkbox" checked={local} onChange={(e) => { setLocal(e.target.checked); if (!e.target.checked) onChange({ override: null }); }} />
            Different wording for this step only (local variation, English)
          </label>
          {local && (
            <Textarea value={step.override?.en ?? ""} rows={2} className="text-sm" placeholder={String(msg?.text.en ?? "")}
                      onChange={(e) => onChange({ override: { en: e.target.value } })} />
          )}
        </>
      )}
    </div>
  );
}

function AskEditor({ step, steps, flow, editor, onChange }: { step: FlowStep; steps: string[]; flow: Flow; editor: Editor; onChange: (p: Partial<FlowStep>) => void }) {
  const on = step.on ?? {};
  const keys = step.expect === "choice" ? [...(step.choices ?? []).map((c) => c.id), "no", "unclear"] : ["yes", "no", "unclear"];
  const consent = editor.capabilities.capabilities.filter((c) => c.consent);
  return (
    <div className="space-y-2 rounded-md bg-muted/40 p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-muted-foreground">Waits for</span>
        <Select value={step.expect ?? "yes_no"} onValueChange={(v) => onChange({ expect: v as FlowStep["expect"] })}>
          <SelectTrigger size="sm" className="w-40"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value="yes_no">Yes or no</SelectItem><SelectItem value="choice">A choice</SelectItem></SelectContent>
        </Select>
        <span className="text-muted-foreground">Asks permission for</span>
        <Select value={step.confirms || "__none"} onValueChange={(v) => onChange({ confirms: v === "__none" ? undefined : v })}>
          <SelectTrigger size="sm" className="w-48"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value="__none">Nothing</SelectItem>{consent.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent>
        </Select>
        <span className="text-muted-foreground">Save answer as</span>
        <Input value={step.save_as ?? ""} onChange={(e) => onChange({ save_as: e.target.value.replace(/[^a-z_]/g, "") })} className="h-8 w-28" />
      </div>
      {step.expect === "choice" && (
        <div className="space-y-1.5">
          {(step.choices ?? []).map((c, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <Input value={c.id} onChange={(e) => onChange({ choices: (step.choices ?? []).map((x, j) => j === i ? { ...x, id: e.target.value.replace(/[^a-z_]/g, "") } : x) })}
                     className="h-8 w-28" aria-label="Option id" />
              <Input value={(c.words.en ?? []).join(", ")} placeholder="Words that mean it (English, comma separated)"
                     onChange={(e) => onChange({ choices: (step.choices ?? []).map((x, j) => j === i ? { ...x, words: { ...x.words, en: e.target.value.split(",").map((w) => w.trim()).filter(Boolean) } } : x) })}
                     className="h-8 min-w-0 flex-1 basis-56" />
              <Button size="icon" variant="ghost" className="size-7" onClick={() => onChange({ choices: (step.choices ?? []).filter((_, j) => j !== i) })}><Trash2 /></Button>
            </div>
          ))}
          <Button size="sm" variant="outline" onClick={() => onChange({ choices: [...(step.choices ?? []), { id: `option_${(step.choices ?? []).length + 1}`, label: "", words: { en: [] } }] })}>
            <Plus /> Add option
          </Button>
        </div>
      )}
      {keys.map((k) => (
        <div key={k} className="flex flex-wrap items-center gap-2">
          <span className="w-40 shrink-0">{k === "unclear" ? "Still not clear (after asking again)" : k === "yes" ? "Caller says yes" : k === "no" ? "Caller says no" : `Caller picks ${k}`}</span>
          <StepPicker value={on[k]} steps={steps} flow={flow} onChange={(v) => onChange({ on: { ...on, [k]: v ?? "" } })} />
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2">
        <span className="w-40 shrink-0 text-muted-foreground">Asking again says</span>
        <ResponsePicker value={step.reprompt} editor={editor} onChange={(v) => onChange({ reprompt: v })} />
      </div>
    </div>
  );
}

function UseEditor({ step, editor, fields, onChange }: { step: FlowStep; editor: Editor; fields: FieldOption[]; onChange: (p: Partial<FlowStep>) => void }) {
  const cap = editor.capabilities.capabilities.find((c) => c.id === step.capability);
  return (
    <div className="space-y-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <Select value={step.capability ?? ""} onValueChange={(v) => onChange({ capability: v, args: {} })}>
          <SelectTrigger size="sm" className="w-full sm:w-64"><SelectValue placeholder="Pick a capability" /></SelectTrigger>
          <SelectContent>{editor.capabilities.capabilities.map((c) => <SelectItem key={c.id} value={c.id}>{c.name}</SelectItem>)}</SelectContent>
        </Select>
        <span className="text-muted-foreground">Save the result as</span>
        <Input value={step.save_as ?? ""} onChange={(e) => onChange({ save_as: e.target.value.replace(/[^a-z_]/g, "") })} className="h-8 w-28" />
        {cap?.needs_verification && <Badge variant="outline">Needs a verified caller</Badge>}
        {cap?.consent && <Badge variant="outline" className="border-warning text-warning">Needs the caller&apos;s yes</Badge>}
      </div>
      {cap && <p className="text-muted-foreground">{cap.about}</p>}
      {cap?.inputs.map((input) => {
        const v = step.args?.[input.name] ?? "";
        const literal = v.startsWith("=");
        return (
          <div key={input.name} className="flex flex-wrap items-center gap-2">
            <span className="w-40 shrink-0">{input.label}</span>
            {literal ? (
              <Input value={v.slice(1)} onChange={(e) => onChange({ args: { ...(step.args ?? {}), [input.name]: `=${e.target.value}` } })} className="h-8 w-40" />
            ) : <FieldPicker value={v} fields={fields} onChange={(x) => onChange({ args: { ...(step.args ?? {}), [input.name]: x } })} />}
            <Button size="sm" variant="ghost" onClick={() => onChange({ args: { ...(step.args ?? {}), [input.name]: literal ? "" : "=" } })}>
              {literal ? "Use a field" : "Type a value"}
            </Button>
          </div>
        );
      })}
      {cap && (
        <div className="rounded-md bg-muted/40 p-2">
          <p className="font-medium">It can return</p>
          <ul className="mt-1 space-y-0.5">{Object.entries(cap.statuses).map(([k, v]) => <li key={k}><code>{k}</code>: {v}</li>)}</ul>
          <p className="mt-1 text-muted-foreground">Handle each of these in a Decide step after this one.</p>
        </div>
      )}
    </div>
  );
}

function BranchEditor({ step, steps, flow, fields, onChange }: {
  step: FlowStep; steps: string[]; flow: Flow; fields: FieldOption[]; onChange: (p: Partial<FlowStep>) => void;
}) {
  const rules = step.rules ?? [];
  const setRule = (i: number, patch: Partial<NonNullable<FlowStep["rules"]>[number]>) =>
    onChange({ rules: rules.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  const moveRule = (i: number, by: -1 | 1) => {
    const out = [...rules];
    const j = i + by;
    if (j < 0 || j >= out.length) return;
    [out[i], out[j]] = [out[j], out[i]];
    onChange({ rules: out });
  };
  return (
    <div className="space-y-2">
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><GitBranch className="size-3.5" /> Checked in order: the first rule that matches decides.</p>
      {rules.map((rule, i) => (
        <div key={i} className="space-y-2 rounded-md border p-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="outline">{i + 1}</Badge>
            <Input value={rule.label} onChange={(e) => setRule(i, { label: e.target.value })} placeholder="In plain words, e.g. Caller asked about a hold"
                   className="h-8 min-w-0 flex-1 basis-56" />
            <Button size="icon" variant="ghost" className="size-7" disabled={i === 0} onClick={() => moveRule(i, -1)}><ArrowUp /></Button>
            <Button size="icon" variant="ghost" className="size-7" disabled={i === rules.length - 1} onClick={() => moveRule(i, 1)}><ArrowDown /></Button>
            <Button size="icon" variant="ghost" className="size-7" onClick={() => onChange({ rules: rules.filter((_, j) => j !== i) })}><Trash2 /></Button>
          </div>
          {rule.when.map((c, k) => (
            <CondRow key={k} cond={c} fields={fields} first={k === 0}
                     onChange={(nc) => setRule(i, { when: rule.when.map((x, m) => (m === k ? nc : x)) })}
                     onRemove={() => setRule(i, { when: rule.when.filter((_, m) => m !== k) })} />
          ))}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Button size="sm" variant="ghost" onClick={() => setRule(i, { when: [...rule.when, { field: "", op: "is", value: "" }] })}><Plus /> And</Button>
            <span className="ml-auto text-muted-foreground">then go to</span>
            <StepPicker value={rule.next} steps={steps} flow={flow} finish onChange={(v) => setRule(i, { next: v })} />
          </div>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Button size="sm" variant="outline" onClick={() => onChange({ rules: [...rules, { label: "", when: [{ field: "", op: "is", value: "" }], next: null }] })}>
          <Plus /> Add rule
        </Button>
        <span className="ml-auto text-muted-foreground">Otherwise go to</span>
        <StepPicker value={step.else} steps={steps} flow={flow} finish onChange={(v) => onChange({ else: v })} />
      </div>
    </div>
  );
}

export function CondRow({ cond, fields, first, onChange, onRemove }: { cond: Cond; fields: FieldOption[]; first: boolean; onChange: (c: Cond) => void; onRemove: () => void }) {
  const spec = fields.find((f) => f.path === cond.field);
  const ops = spec?.operators ?? ["is"];
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      <span className="w-10 text-muted-foreground">{first ? "When" : "and"}</span>
      <FieldPicker value={cond.field} fields={fields} onChange={(v) => onChange({ field: v, op: fields.find((f) => f.path === v)?.operators[0] ?? "is" })} />
      <Select value={cond.op} onValueChange={(v) => onChange({ ...cond, op: v })}>
        <SelectTrigger size="sm" className="w-32"><SelectValue /></SelectTrigger>
        <SelectContent>{ops.map((o) => <SelectItem key={o} value={o}>{OP_LABEL[o] ?? o}</SelectItem>)}</SelectContent>
      </Select>
      {!NO_VALUE.has(cond.op) && (spec?.values?.length ? (
        <Select value={cond.value === "" ? "_none" : String(cond.value ?? "")} onValueChange={(v) => onChange({ ...cond, value: v === "_none" ? "" : v })}>
          <SelectTrigger size="sm" className="w-36"><SelectValue placeholder="value" /></SelectTrigger>
          <SelectContent>{spec.values.map((v) => <SelectItem key={v || "_"} value={v || "_none"}>{v || "(none)"}</SelectItem>)}</SelectContent>
        </Select>
      ) : (
        <Input value={String(cond.value ?? "")} onChange={(e) => onChange({ ...cond, value: e.target.value })} className="h-8 w-32" placeholder="value" />
      ))}
      <Button size="icon" variant="ghost" className="size-7" onClick={onRemove} title="Remove condition"><Trash2 /></Button>
      {!spec && cond.field && <span className="flex items-center gap-1 text-destructive"><CircleAlert className="size-3" /> unknown field</span>}
    </div>
  );
}
