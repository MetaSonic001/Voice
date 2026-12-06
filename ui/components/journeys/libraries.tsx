"use client";

// Libraries: the items journeys share (ADR 0035). Intents (what callers ask, with examples), responses (every sentence,
// with where it is used), phrases (reusable fragments and the rule that picks each version), capabilities and patterns
// (what the platform can do, read-only) and requests (what it can't do yet). Plus the AI drafter for a new journey.
import { Bot, Boxes, CheckCircle2, MessageSquareText, Plus, Puzzle, Repeat, Save, Search, Sparkles, Trash2, XCircle } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { Confirm, human, Problems } from "@/components/journeys/common";
import { CondRow, type FieldOption } from "@/components/journeys/flow-editor";
import { MessageCard, type Shared } from "@/components/journeys/messages";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { type CapabilityRequest, type DraftProposal, type FieldSpec, type Intent, type Phrase, platform } from "@/lib/api";

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 50);

export function Libraries(props: Shared & { author: string }) {
  return (
    <Tabs defaultValue="intents">
      <div className="max-w-full overflow-x-auto">
        <TabsList>
          <TabsTrigger value="intents">Intents</TabsTrigger>
          <TabsTrigger value="responses">Responses</TabsTrigger>
          <TabsTrigger value="phrases">Phrases</TabsTrigger>
          <TabsTrigger value="capabilities">Capabilities</TabsTrigger>
          <TabsTrigger value="patterns">Patterns</TabsTrigger>
          <TabsTrigger value="requests">Requests</TabsTrigger>
        </TabsList>
      </div>
      <TabsContent value="intents" className="mt-3"><Intents {...props} /></TabsContent>
      <TabsContent value="responses" className="mt-3"><Responses {...props} /></TabsContent>
      <TabsContent value="phrases" className="mt-3"><Phrases {...props} /></TabsContent>
      <TabsContent value="capabilities" className="mt-3"><Capabilities {...props} /></TabsContent>
      <TabsContent value="patterns" className="mt-3"><Patterns {...props} /></TabsContent>
      <TabsContent value="requests" className="mt-3"><AllRequests author={props.author} /></TabsContent>
    </Tabs>
  );
}

// ───────── intents ─────────

function Intents({ editor, onSave }: Shared & { author: string }) {
  const [creating, setCreating] = useState({ name: "", description: "", journey: "", examples: "" });
  const [check, setCheck] = useState<Awaited<ReturnType<typeof platform.checkRouting>> | null>(null);
  const [busy, setBusy] = useState(false);
  const customFlows = Object.values(editor.flows).filter((f) => f.hook === "custom");
  const problems = editor.problems.filter((p) => p.area === "intent");
  const total = Object.values(editor.intents).reduce((n, i) => n + Object.values(i.examples).flat().length, 0);
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-base"><MessageSquareText className="size-4" /> Intents</CardTitle>
          <CardDescription>
            What a caller can ask, with the words they use. Built-in intents are recognised by the agent&apos;s code: their examples
            are your test set. Your own intents are taught to the AI from your examples, and only once their journey runs on calls
            (compare, then live). If the agent misunderstood a caller, improve the intent; if it understood but handled it badly,
            change the journey.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          <Problems items={problems} />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" disabled={busy} onClick={async () => {
              setBusy(true);
              try { setCheck(await platform.checkRouting(null, 20)); } catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
            }}><Search /> {busy ? "Checking…" : "Check recognition (20 examples)"}</Button>
            <span className="text-xs text-muted-foreground">Runs examples through the real AI: one call each ({total} examples in all).</span>
          </div>
          {check && (
            <div className="space-y-1 text-xs">
              <p className="text-sm">{check.right} of {check.checked} examples reached the right intent.</p>
              {check.results.filter((r) => !r.ok).map((r, i) => (
                <p key={i} className="flex gap-1.5 break-words"><XCircle className="size-3.5 shrink-0 text-destructive" />
                  “{r.example}” → {r.error ? `error (${r.error})` : editor.intents[r.got]?.name ?? (r.got || "nothing")}, expected {editor.intents[r.intent]?.name}</p>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
      {Object.values(editor.intents).map((i) => <IntentCard key={i.id} intent={i} editor={editor} onSave={onSave} />)}
      <Card className="border-dashed">
        <CardHeader><CardTitle className="text-base">New intent</CardTitle>
          <CardDescription>For a journey you built that starts from your own intents (How it starts: custom).</CardDescription></CardHeader>
        <CardContent className="space-y-2">
          <Input value={creating.name} onChange={(e) => setCreating({ ...creating, name: e.target.value })} placeholder="Name, e.g. Branch opening hours" />
          <Input value={creating.description} onChange={(e) => setCreating({ ...creating, description: e.target.value })} placeholder="What the caller wants, in a sentence" />
          <Select value={creating.journey} onValueChange={(v) => setCreating({ ...creating, journey: v })}>
            <SelectTrigger className="w-full sm:w-72"><SelectValue placeholder={customFlows.length ? "Journey it starts" : "No journey starts from your intents yet"} /></SelectTrigger>
            <SelectContent>{customFlows.map((f) => <SelectItem key={f.id} value={f.id}>{f.name}</SelectItem>)}</SelectContent>
          </Select>
          <Textarea rows={3} value={creating.examples} onChange={(e) => setCreating({ ...creating, examples: e.target.value })}
                    placeholder="What callers say, one per line (English). Add Hindi and Hinglish after creating it." />
          <Button size="sm" disabled={creating.name.trim().length < 3 || !creating.journey} onClick={async () => {
            const id = slug(creating.name);
            const intent: Intent = { id, name: creating.name.trim(), description: creating.description.trim(), journey: creating.journey,
              status: "enabled", recognition: "custom", examples: { en: creating.examples.split("\n").map((x) => x.trim()).filter(Boolean) } };
            if (await onSave({ intents: { [id]: intent } }, "Intent added to the draft.")) setCreating({ name: "", description: "", journey: "", examples: "" });
          }}><Plus /> Add intent</Button>
        </CardContent>
      </Card>
    </div>
  );
}

function IntentCard({ intent, editor, onSave }: Pick<Shared, "editor" | "onSave"> & { intent: Intent }) {
  const [examples, setExamples] = useState<Record<string, string>>({});
  useEffect(() => setExamples(Object.fromEntries(editor.languages.filter((l) => l.spoken).map((l) => [l.code, (intent.examples[l.code] ?? []).join("\n")]))), [intent, editor.languages]);
  const dirty = Object.entries(examples).some(([k, v]) => v !== (intent.examples[k] ?? []).join("\n"));
  const save = (patch: Partial<Intent>, ok: string) => onSave({ intents: { [intent.id]: { ...intent, ...patch } } }, ok);
  return (
    <Card className="py-4">
      <CardContent className="space-y-2 px-4 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <p className="font-medium">{intent.name}</p>
          <Badge variant="secondary">{intent.recognition === "custom" ? "Your intent" : "Built-in"}</Badge>
          {intent.status !== "enabled" && <Badge variant="outline">{human(intent.status)}</Badge>}
          <span className="text-xs text-muted-foreground">→ {editor.tree.flatMap((d) => d.journeys).find((j) => j.id === intent.journey)?.name ?? intent.journey}</span>
          <span className="ml-auto flex gap-1">
            <Button size="sm" variant="ghost" onClick={() => void save({ status: intent.status === "enabled" ? "disabled" : "enabled" },
              intent.status === "enabled" ? "Intent disabled in the draft." : "Intent enabled in the draft.")}>
              {intent.status === "enabled" ? "Disable" : "Enable"}
            </Button>
            {intent.recognition === "custom" && (
              <Confirm trigger={<Button size="sm" variant="ghost"><Trash2 /> Remove</Button>} title={`Remove ${intent.name}?`} destructive
                       text="Callers' words won't reach its journey any more (from the next release)." action="Remove"
                       onConfirm={() => void onSave({ intents: { [intent.id]: null } }, "Intent removed from the draft.")} />
            )}
          </span>
        </div>
        <p className="text-xs text-muted-foreground">{intent.description}</p>
        <div className="grid gap-2 md:grid-cols-3">
          {editor.languages.filter((l) => l.spoken).map((l) => (
            <label key={l.code} className="space-y-1 text-xs">
              <span className="text-muted-foreground">{l.name} examples (one per line)</span>
              <Textarea rows={3} value={examples[l.code] ?? ""} onChange={(e) => setExamples({ ...examples, [l.code]: e.target.value })} className="text-sm" />
            </label>
          ))}
        </div>
        {dirty && <Button size="sm" onClick={() => void save({ examples: Object.fromEntries(Object.entries(examples).map(([k, v]) => [k, v.split("\n").map((x) => x.trim()).filter(Boolean)])) }, "Examples saved to the draft.")}><Save /> Save examples</Button>}
      </CardContent>
    </Card>
  );
}

// ───────── responses ─────────

function Responses(props: Shared & { author: string }) {
  const { editor, onSave } = props;
  const [q, setQ] = useState("");
  const [only, setOnly] = useState("all");
  const [page, setPage] = useState(1);
  const [name, setName] = useState("");
  const [english, setEnglish] = useState("");
  const ids = useMemo(() => Object.entries(editor.messages).filter(([id, m]) => {
    if (only === "created" && !m.created) return false;
    if (only === "unnamed" && m.named) return false;
    if (only === "unused" && (editor.usage[id] ?? []).length) return false;
    return !q || `${id} ${m.name} ${Object.values(m.text).join(" ")}`.toLowerCase().includes(q.toLowerCase());
  }).map(([id]) => id), [editor, q, only]);
  return (
    <div className="space-y-3">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Responses</CardTitle>
          <CardDescription>Every sentence the agent can say, with its name, when it is said and where it is used. A sentence used in
            several places changes everywhere: give one step its own wording with a local variation in the Flow view.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap gap-2">
            <Input value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="Search" className="sm:w-64" />
            <Select value={only} onValueChange={(v) => { setOnly(v); setPage(1); }}>
              <SelectTrigger className="w-48"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All</SelectItem><SelectItem value="created">Made on this page</SelectItem>
                <SelectItem value="unnamed">Not named yet</SelectItem><SelectItem value="unused">Not used anywhere</SelectItem>
              </SelectContent>
            </Select>
            <span className="self-center text-xs text-muted-foreground">{ids.length} shown</span>
          </div>
          <div className="space-y-2 rounded-md border border-dashed p-3">
            <p className="text-sm font-medium">New response</p>
            <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Readable name, e.g. Hold clearing time" />
            <Textarea rows={2} value={english} onChange={(e) => setEnglish(e.target.value)} placeholder="The English sentence. Blanks the journey fills: {name}. No figures: they come from fields." />
            <Button size="sm" variant="outline" disabled={name.trim().length < 3 || english.trim().length < 3} onClick={async () => {
              let id = `pm.${slug(name)}`;
              for (let n = 2; editor.messages[id]; n++) id = `pm.${slug(name)}_${n}`;
              if (await onSave({ responses: { [id]: { name: name.trim() } }, messages: { [id]: { en: english.trim() } } }, "Response created. Translate it, then use it in a journey.")) {
                setName(""); setEnglish("");
              }
            }}><Plus /> Create</Button>
          </div>
        </CardContent>
      </Card>
      {ids.slice(0, page * 25).map((id) => (
        <div key={id} className="space-y-1">
          <MessageCard id={id} {...props} />
          {editor.messages[id].created && !(editor.usage[id] ?? []).length && (
            <Button size="sm" variant="ghost" onClick={() => void onSave({ responses: { [id]: null } }, "Response removed.")}><Trash2 /> Remove (unused)</Button>
          )}
        </div>
      ))}
      {ids.length > page * 25 && <Button variant="outline" onClick={() => setPage((p) => p + 1)}>Show more</Button>}
    </div>
  );
}

// ───────── phrases ─────────

function phraseFields(editor: Shared["editor"], subject: string): FieldOption[] {
  const out: FieldOption[] = editor.capabilities.request.map((f) => ({ path: `request.${f.name}`, label: f.label, kind: f.kind,
    operators: f.operators, values: f.values, group: "What the caller asked" }));
  const item = editor.capabilities.capabilities.flatMap((c) => c.outputs).find((o) => o.kind === "list" && o.name === "accounts")?.fields ?? [];
  for (const f of item as FieldSpec[]) out.push({ path: `${subject}.${f.name}`, label: f.label, kind: f.kind, operators: f.operators, values: f.values, group: `The ${subject}` });
  return out;
}

function Phrases({ editor, onSave }: Shared & { author: string }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">Reusable pieces of a sentence (like how an account is named), with the rule that picks
        each version. Changing one changes every sentence that uses it.</p>
      {Object.values(editor.phrases).map((p) => <PhraseCard key={p.id} phrase={p} editor={editor} onSave={onSave} />)}
    </div>
  );
}

function PhraseCard({ phrase, editor, onSave }: Pick<Shared, "editor" | "onSave"> & { phrase: Phrase }) {
  const [draft, setDraft] = useState(phrase);
  useEffect(() => setDraft(phrase), [phrase]);
  const fields = phraseFields(editor, phrase.subject || "account");
  const dirty = JSON.stringify(draft) !== JSON.stringify(phrase);
  const usedBy = editor.phrase_usage[phrase.id] ?? [];
  const setVariant = (i: number, patch: Partial<Phrase["variants"][number]>) =>
    setDraft({ ...draft, variants: draft.variants.map((v, j) => (j === i ? { ...v, ...patch } : v)) });
  return (
    <Card className="py-4">
      <CardContent className="space-y-2 px-4 text-sm">
        <p className="flex flex-wrap items-center gap-2 font-medium"><Puzzle className="size-4" /> {phrase.name} <code className="text-[11px] font-normal text-muted-foreground">{phrase.id}</code></p>
        {phrase.about && <p className="text-xs text-muted-foreground">{phrase.about}</p>}
        {phrase.code_rule && <p className="text-xs text-warning">Code-managed journeys use a fixed rule: {phrase.code_rule}</p>}
        {draft.variants.map((v, i) => (
          <div key={i} className="space-y-1.5 rounded-md border p-2">
            <Input value={v.label} onChange={(e) => setVariant(i, { label: e.target.value })} className="h-8" aria-label="When, in plain words" />
            {v.when.map((c, k) => (
              <CondRow key={k} cond={c} fields={fields} first={k === 0} onChange={(nc) => setVariant(i, { when: v.when.map((x, m) => (m === k ? nc : x)) })}
                       onRemove={() => setVariant(i, { when: v.when.filter((_, m) => m !== k) })} />
            ))}
            <p className="text-xs">Says: <i>{editor.messages[v.response]?.name ?? v.response}</i> — “{String(editor.messages[v.response]?.text.en ?? "")}”</p>
            <Button size="sm" variant="ghost" onClick={() => setVariant(i, { when: [...v.when, { field: "", op: "is", value: "" }] })}><Plus /> And</Button>
          </div>
        ))}
        <p className="text-xs">Otherwise: <i>{editor.messages[draft.default.response]?.name ?? draft.default.response}</i> — “{String(editor.messages[draft.default.response]?.text.en ?? "")}”</p>
        {usedBy.length > 0 && <p className="text-xs text-muted-foreground">Used by: {usedBy.map((u) => `${editor.flows[u.journey]?.name ?? u.journey} › ${u.label}`).join(" · ")}</p>}
        {dirty && <Button size="sm" onClick={() => void onSave({ phrases: { [phrase.id]: draft } }, "Phrase saved to the draft. Run the tests of the journeys that use it.")}><Save /> Save</Button>}
      </CardContent>
    </Card>
  );
}

// ───────── capabilities and patterns (read only) ─────────

function FieldList({ fields }: { fields: FieldSpec[] }) {
  return (
    <ul className="ml-4 list-disc space-y-0.5">
      {fields.map((f) => (
        <li key={f.name} className="break-words"><b>{f.label}</b> <span className="text-muted-foreground">({f.kind}{f.values ? `: ${f.values.filter(Boolean).join(", ")}` : ""})</span>
          {f.about && <span className="text-muted-foreground"> — {f.about}</span>}
          {f.fields && <FieldList fields={f.fields} />}</li>
      ))}
    </ul>
  );
}

function Capabilities({ editor }: Shared & { author: string }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">What journeys can ask the bank to do. Engineering builds these and enforces who may use
        them; you combine them into journeys. Need another? Raise a request from the journey that needs it.</p>
      {editor.capabilities.capabilities.map((c) => (
        <Card key={c.id} className="py-4">
          <CardContent className="space-y-2 px-4 text-sm">
            <p className="flex flex-wrap items-center gap-2 font-medium"><Boxes className="size-4" /> {c.name}
              <Badge variant="secondary">{c.kind === "action" ? "Changes something" : "Reads"}</Badge>
              {c.needs_verification && <Badge variant="outline">Verified caller</Badge>}
              {c.consent && <Badge variant="outline" className="border-warning text-warning">Caller&apos;s yes first</Badge>}</p>
            <p className="text-xs text-muted-foreground">{c.about}</p>
            <div className="grid gap-3 text-xs md:grid-cols-2">
              <div><p className="font-medium">It needs</p><FieldList fields={c.inputs} /></div>
              <div><p className="font-medium">It gives back</p><FieldList fields={c.outputs} /></div>
            </div>
            <div className="text-xs"><p className="font-medium">Results (handle every one)</p>
              <ul className="ml-4 list-disc">{Object.entries(c.statuses).map(([k, v]) => <li key={k}><code>{k}</code>: {v}</li>)}</ul></div>
            <p className="text-xs text-muted-foreground">Discloses: {c.discloses}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function Patterns({ editor }: Shared & { author: string }) {
  return (
    <div className="grid gap-3 md:grid-cols-2">
      {Object.values(editor.patterns).map((p) => (
        <Card key={p.id} className="py-4">
          <CardContent className="space-y-1.5 px-4 text-sm">
            <p className="flex items-center gap-2 font-medium"><Repeat className="size-4" /> {p.name}</p>
            <p className="text-xs break-words">{p.what}</p>
            {Object.entries(p.settings).length > 0 && <p className="text-xs text-muted-foreground">{Object.entries(p.settings).map(([k, v]) => `${k}: ${v}`).join(" · ")}</p>}
            {p.responses.length > 0 && <p className="text-xs text-muted-foreground break-words">Says: {p.responses.map((r) => editor.messages[r]?.name ?? r).join(", ")} (edit them in Responses)</p>}
            <p className="text-xs"><span className="font-medium">In a journey:</span> {p.override}</p>
            <p className="text-[11px] text-muted-foreground">Code: {p.where}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function AllRequests({ author }: { author: string }) {
  const [items, setItems] = useState<CapabilityRequest[]>([]);
  const load = useCallback(() => platform.requests().then(setItems).catch(() => setItems([])), []);
  useEffect(() => void load(), [load]);
  return (
    <div className="space-y-2">
      {!items.length && <p className="text-sm text-muted-foreground">No requests yet. Raise one from the journey that needs it (Overview).</p>}
      {items.map((r) => <RequestRow key={r.id} r={r} author={author} onDone={load} />)}
    </div>
  );
}

function RequestRow({ r, author, onDone }: { r: CapabilityRequest; author: string; onDone: () => void }) {
  const [note, setNote] = useState(r.note);
  return (
    <Card className="py-3">
      <CardContent className="space-y-1.5 px-4 text-sm">
        <p className="flex flex-wrap items-center gap-2"><Badge variant="secondary">{human(r.status)}</Badge>
          <span className="text-xs text-muted-foreground">{r.journey || "no journey"} · {new Date(r.created_at).toLocaleDateString()} · {r.author}</span></p>
        <p className="break-words">{r.need}</p>
        {r.sample && <p className="text-xs break-words text-muted-foreground">Sample: {r.sample}</p>}
        {r.expected && <p className="text-xs break-words text-muted-foreground">Expected: {r.expected}</p>}
        {r.missing && <p className="text-xs break-words text-muted-foreground">Missing: {r.missing}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Engineering note" className="h-8 min-w-0 flex-1 basis-56" />
          <Select value={r.status} onValueChange={async (v) => { await platform.updateRequest(r.id, v, note, author); onDone(); }}>
            <SelectTrigger size="sm" className="w-48"><SelectValue /></SelectTrigger>
            <SelectContent>{["open", "reviewing", "available_to_test", "resolved", "declined"].map((s) => <SelectItem key={s} value={s}>{human(s)}</SelectItem>)}</SelectContent>
          </Select>
        </div>
      </CardContent>
    </Card>
  );
}

// ───────── a new journey drafted by the AI ─────────

export function DraftWithAI({ editor, onSave, onOpen }: Pick<Shared, "editor" | "onSave"> & { onOpen: (journeyId: string) => void }) {
  const [brief, setBrief] = useState("");
  const [domain, setDomain] = useState(editor.tree[0]?.id ?? "");
  const [proposal, setProposal] = useState<DraftProposal | null>(null);
  const [busy, setBusy] = useState(false);
  async function accept() {
    if (!proposal) return;
    const flow = proposal.changes.flows?.[proposal.journey];
    const tree = editor.tree.map((d) => d.id === domain ? { ...d, journeys: [...d.journeys, { id: proposal.journey, name: flow?.name ?? proposal.journey, steps: [] }] } : d);
    if (await onSave({ ...proposal.changes, tree }, "Draft journey added. Review the flow, translate its new sentences and test it.")) {
      setProposal(null); setBrief(""); onOpen(proposal.journey);
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><Sparkles className="size-4" /> Draft a journey with AI</CardTitle>
        <CardDescription>Describe what callers need. The AI builds a first version only from the capabilities above, checks it, and
          lists what it couldn&apos;t decide. Nothing is saved until you add it; it runs in tests only until you switch it on.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        <Textarea rows={3} value={brief} onChange={(e) => setBrief(e.target.value)}
                  placeholder="e.g. A verified caller asks why money is on hold. Explain the hold, what they can use now, and offer the payments team if they don't recognise it." />
        <div className="flex flex-wrap items-center gap-2">
          <Select value={domain} onValueChange={setDomain}>
            <SelectTrigger size="sm" className="w-full sm:w-56"><SelectValue placeholder="Domain" /></SelectTrigger>
            <SelectContent>{editor.tree.map((d) => <SelectItem key={d.id} value={d.id}>{d.name}</SelectItem>)}</SelectContent>
          </Select>
          <Button size="sm" disabled={busy || brief.trim().length < 20} onClick={async () => {
            setBusy(true);
            try { setProposal(await platform.draft(brief, domain)); } catch (e) { toast.error((e as Error).message); } finally { setBusy(false); }
          }}><Bot /> {busy ? "Drafting…" : "Draft it"}</Button>
        </div>
        {proposal && (
          <div className="space-y-2 rounded-md border p-3 text-sm">
            <p className="font-medium">{proposal.changes.flows?.[proposal.journey]?.name} · {Object.keys(proposal.changes.flows?.[proposal.journey]?.steps ?? {}).length} steps ·
              {" "}{Object.keys(proposal.changes.responses ?? {}).length} new sentences · {Object.keys(proposal.changes.tests ?? {}).length} tests</p>
            <ol className="ml-4 list-decimal text-xs">
              {Object.values(proposal.changes.flows?.[proposal.journey]?.steps ?? {}).map((s) => <li key={s.id}>{s.label} <span className="text-muted-foreground">({s.type})</span></li>)}
            </ol>
            {proposal.questions.length > 0 && (
              <div className="text-xs"><p className="font-medium">Questions for you</p>
                <ul className="ml-4 list-disc">{proposal.questions.map((q, i) => <li key={i}>{q}</li>)}</ul></div>
            )}
            <Problems items={proposal.problems} />
            <div className="flex gap-2">
              <Button size="sm" onClick={() => void accept()}><CheckCircle2 /> Add to the draft</Button>
              <Button size="sm" variant="ghost" onClick={() => setProposal(null)}>Discard</Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
