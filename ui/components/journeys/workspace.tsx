"use client";

// One journey, in five views (ADR 0035):
//   Overview  how it starts (intents and their caller examples), who answers (the code, a comparison, or this journey),
//             what it needs (capabilities, verification, consent), problems, and requests for what's missing
//   Flow      the steps and rules (authored journeys)
//   Wording   every sentence it says, in every language
//   Test      try it, saved tests, comparison with the code, AI review
//   Changes   what this draft changes in it, compared with what is live
import { FileCode2, GitPullRequestArrow, PlusCircle, Save, ShieldCheck } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";

import { human, Problems } from "@/components/journeys/common";
import { FlowEditor } from "@/components/journeys/flow-editor";
import { JourneyTest } from "@/components/journeys/journey-test";
import { JourneyView, MessageCard, type Shared } from "@/components/journeys/messages";
import * as ops from "@/components/journeys/tree-ops";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { type CapabilityRequest, type Flow, platform } from "@/lib/api";

export const MODE_LABEL: Record<string, { name: string; about: string }> = {
  legacy: { name: "Code answers", about: "Calls are answered by the code-managed journey. This journey runs only in tests." },
  shadow: { name: "Compare on calls", about: "The code still answers callers; this journey runs alongside, silently, and every difference is recorded on the call." },
  live: { name: "This journey answers", about: "Callers get this journey. Any case it hands back to the code, or an error, is answered by the code." },
};

export function modeBadge(flow: Flow | undefined): string {
  if (!flow) return "Code-managed";
  if (flow.status !== "enabled") return human(flow.status);
  return flow.hook ? MODE_LABEL[flow.mode]?.name ?? flow.mode : "Tests only";
}

export function JourneyWorkspace({ journeyId, author, ...shared }: Shared & { journeyId: string; author: string }) {
  const { editor, onSave } = shared;
  const found = ops.findJourney(editor.tree, journeyId);
  const flow = editor.flows[journeyId];
  const [view, setView] = useState("overview");
  useEffect(() => setView("overview"), [journeyId]);
  if (!found) return <p className="p-6 text-sm text-muted-foreground">Pick a journey on the left.</p>;
  const { domain, journey } = found;
  const errors = (flow?.problems ?? []).filter((p) => p.level === "error").length;

  function createFlow() {
    const f: Flow = { id: journeyId, name: journey.name, description: "", status: "enabled", mode: "legacy", hook: "", entry: [],
      start: "end", steps: { end: { id: "end", type: "end", label: "Answered", outcome: "answered" } }, order: ["end"] };
    void onSave({ flows: { [journeyId]: f } }, "Authored version created. Build it in the Flow view; calls still use the code.");
    setView("flow");
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardDescription>{domain.name}</CardDescription>
          <CardTitle className="flex flex-wrap items-center gap-2 break-words">
            {journey.name}
            <Badge variant={flow?.mode === "live" ? "default" : "secondary"}>{modeBadge(flow)}</Badge>
            {flow?.needs_verification && <Badge variant="outline"><ShieldCheck /> Verified callers</Badge>}
            {errors > 0 && <Badge variant="destructive">{errors} problem{errors === 1 ? "" : "s"}</Badge>}
            {flow?.changed && <Badge variant="outline" className="border-warning text-warning">Changed in draft</Badge>}
          </CardTitle>
          {flow?.description && <CardDescription className="break-words">{flow.description}</CardDescription>}
        </CardHeader>
      </Card>
      <Tabs value={view} onValueChange={setView}>
        <div className="max-w-full overflow-x-auto">
          <TabsList>
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="flow">Flow</TabsTrigger>
            <TabsTrigger value="wording">Wording</TabsTrigger>
            <TabsTrigger value="test" disabled={!flow}>Test</TabsTrigger>
            <TabsTrigger value="changes">Changes</TabsTrigger>
          </TabsList>
        </div>
        <TabsContent value="overview" className="mt-3">
          <Overview journeyId={journeyId} flow={flow} author={author} onCreate={createFlow} {...shared} />
        </TabsContent>
        <TabsContent value="flow" className="mt-3">
          {flow ? <FlowEditor flow={flow} editor={editor} onSave={onSave} /> : <CodeManaged onCreate={createFlow} />}
        </TabsContent>
        <TabsContent value="wording" className="mt-3"><Wording journeyId={journeyId} flow={flow} {...shared} /></TabsContent>
        <TabsContent value="test" className="mt-3">{flow && <JourneyTest flow={flow} editor={editor} onSave={onSave} />}</TabsContent>
        <TabsContent value="changes" className="mt-3"><JourneyChanges journeyId={journeyId} flow={flow} {...shared} /></TabsContent>
      </Tabs>
    </div>
  );
}

function CodeManaged({ onCreate }: { onCreate: () => void }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><FileCode2 className="size-4" /> Runs in code today</CardTitle>
        <CardDescription>
          When each line of this journey plays is decided in Python. You can change every sentence (Wording), and each one says
          when it is used. To decide the steps and rules yourself, create an authored version: build it, test it, compare it
          with the code on calls, then let it answer.
        </CardDescription>
      </CardHeader>
      <CardContent><Button onClick={onCreate}><PlusCircle /> Create an authored version</Button></CardContent>
    </Card>
  );
}

function Overview({ journeyId, flow, author, onCreate, editor, onSave }: Shared & { journeyId: string; flow?: Flow; author: string; onCreate: () => void }) {
  const intents = Object.values(editor.intents).filter((i) => i.journey === journeyId);
  const [settings, setSettings] = useState(flow ? { name: flow.name, description: flow.description, mode: flow.mode, hook: flow.hook, status: flow.status } : null);
  useEffect(() => setSettings(flow ? { name: flow.name, description: flow.description, mode: flow.mode, hook: flow.hook, status: flow.status } : null), [flow]);
  const caps = editor.capabilities.capabilities.filter((c) => flow?.uses?.capabilities.includes(c.id));
  const dirty = flow && settings && (Object.keys(settings) as (keyof typeof settings)[]).some((k) => settings[k] !== flow[k]);
  const live = editor.live_flows[journeyId];
  return (
    <div className="space-y-4">
      {flow && settings ? (
        <Card>
          <CardHeader><CardTitle className="text-base">About this journey</CardTitle></CardHeader>
          <CardContent className="space-y-3 text-sm">
            <Input value={settings.name} onChange={(e) => setSettings({ ...settings, name: e.target.value })} aria-label="Journey name" />
            <Textarea value={settings.description} rows={2} placeholder="What it is for, in a sentence or two"
                      onChange={(e) => setSettings({ ...settings, description: e.target.value })} />
            <div className="grid gap-3 md:grid-cols-3">
              <label className="space-y-1">
                <span className="text-xs text-muted-foreground">Who answers callers</span>
                <Select value={settings.mode} onValueChange={(v) => setSettings({ ...settings, mode: v as Flow["mode"] })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>{editor.modes.map((m) => <SelectItem key={m} value={m}>{MODE_LABEL[m]?.name ?? m}</SelectItem>)}</SelectContent>
                </Select>
                <span className="block text-xs text-muted-foreground">{MODE_LABEL[settings.mode]?.about}</span>
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted-foreground">How it starts in a call</span>
                <Select value={settings.hook || "_none"} onValueChange={(v) => setSettings({ ...settings, hook: v === "_none" ? "" : v })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>{Object.entries(editor.hooks).map(([k]) => <SelectItem key={k || "_none"} value={k || "_none"}>{k ? human(k) : "Not in calls (tests only)"}</SelectItem>)}</SelectContent>
                </Select>
                <span className="block text-xs text-muted-foreground">{editor.hooks[settings.hook]}</span>
              </label>
              <label className="space-y-1">
                <span className="text-xs text-muted-foreground">Status</span>
                <Select value={settings.status} onValueChange={(v) => setSettings({ ...settings, status: v as Flow["status"] })}>
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>{["enabled", "disabled", "archived"].map((s) => <SelectItem key={s} value={s}>{human(s)}</SelectItem>)}</SelectContent>
                </Select>
                <span className="block text-xs text-muted-foreground">Disabled and archived journeys never run; archived ones are hidden but kept for history.</span>
              </label>
            </div>
            {live && <p className="text-xs text-muted-foreground">Live now: {MODE_LABEL[live.mode]?.name ?? live.mode} ({live.status}).</p>}
            <Button size="sm" disabled={!dirty} onClick={() => void onSave({ flows: { [journeyId]: { ...flow, ...settings } } }, "Saved to the draft.")}><Save /> Save</Button>
          </CardContent>
        </Card>
      ) : <CodeManaged onCreate={onCreate} />}

      <Card>
        <CardHeader>
          <CardTitle className="text-base">How callers get here</CardTitle>
          <CardDescription>The intents that start this journey, with the words callers use. Edit them in Libraries › Intents.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2 text-sm">
          {flow?.hook === "personal" && flow.entry.map((e, i) => <p key={i} className="text-xs"><Badge variant="outline">Entry</Badge> {e.label}</p>)}
          {intents.map((i) => (
            <div key={i.id} className="rounded-md border p-2">
              <p className="flex flex-wrap items-center gap-2 font-medium">{i.name}
                <Badge variant="secondary">{i.recognition === "custom" ? "Recognised from your examples" : "Recognised by code"}</Badge></p>
              <p className="text-xs break-words text-muted-foreground">{Object.values(i.examples).flat().slice(0, 4).map((e) => `“${e}”`).join(" · ")}</p>
            </div>
          ))}
          {!intents.length && <p className="text-xs text-muted-foreground">No intent points here yet.</p>}
        </CardContent>
      </Card>

      {flow && (
        <Card>
          <CardHeader><CardTitle className="text-base">What it needs</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-sm">
            {caps.map((c) => (
              <div key={c.id} className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{c.name}</span>
                {c.needs_verification && <Badge variant="outline">Verified caller</Badge>}
                {c.consent && <Badge variant="outline" className="border-warning text-warning">Caller&apos;s yes</Badge>}
                <span className="text-xs text-muted-foreground">{c.about}</span>
              </div>
            ))}
            {!caps.length && <p className="text-xs text-muted-foreground">No bank capability: anyone can reach it, no verification needed.</p>}
            <Problems items={flow.problems ?? []} />
          </CardContent>
        </Card>
      )}
      <Requests journeyId={journeyId} author={author} />
    </div>
  );
}

function Requests({ journeyId, author }: { journeyId: string; author: string }) {
  const [items, setItems] = useState<CapabilityRequest[]>([]);
  const [form, setForm] = useState({ need: "", sample: "", expected: "", missing: "" });
  const load = useCallback(() => platform.requests(journeyId).then(setItems).catch(() => setItems([])), [journeyId]);
  useEffect(() => void load(), [load]);
  async function add() {
    try {
      await platform.addRequest({ journey: journeyId, ...form, author });
      setForm({ need: "", sample: "", expected: "", missing: "" });
      toast.success("Request sent to engineering. It stays visible here.");
      void load();
    } catch (e) {
      toast.error((e as Error).message);
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2 text-base"><GitPullRequestArrow className="size-4" /> Requests</CardTitle>
        <CardDescription>Need data or an action the platform can&apos;t do yet? Describe it here; engineering adds it as a capability.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {items.map((r) => (
          <div key={r.id} className="rounded-md border p-2">
            <p className="flex flex-wrap items-center gap-2"><Badge variant="secondary">{human(r.status)}</Badge>
              <span className="min-w-0 flex-1 break-words">{r.need}</span></p>
            {r.note && <p className="text-xs break-words text-muted-foreground">Engineering: {r.note}</p>}
          </div>
        ))}
        <Textarea rows={2} value={form.need} onChange={(e) => setForm({ ...form, need: e.target.value })} placeholder="What does the caller need? (e.g. know when a hold will clear)" />
        <div className="grid gap-2 md:grid-cols-3">
          <Textarea rows={2} value={form.sample} onChange={(e) => setForm({ ...form, sample: e.target.value })} placeholder="A sample conversation" />
          <Textarea rows={2} value={form.expected} onChange={(e) => setForm({ ...form, expected: e.target.value })} placeholder="What should happen" />
          <Textarea rows={2} value={form.missing} onChange={(e) => setForm({ ...form, missing: e.target.value })} placeholder="What data or action is missing (if you know)" />
        </div>
        <Button size="sm" variant="outline" disabled={form.need.trim().length < 10} onClick={() => void add()}>Send request</Button>
      </CardContent>
    </Card>
  );
}

function Wording({ journeyId, flow, ...shared }: Shared & { journeyId: string; flow?: Flow }) {
  const inTree = shared.editor.tree.some((d) => d.journeys.some((j) => j.id === journeyId && j.steps.some((s) => s.messages.length)));
  const used = flow?.uses?.responses ?? [];
  return (
    <div className="space-y-3">
      {flow && used.length > 0 && (
        <>
          <p className="text-sm text-muted-foreground">Sentences this journey&apos;s steps say:</p>
          {used.map((mid) => <MessageCard key={mid} id={mid} {...shared} />)}
        </>
      )}
      {inTree && (
        <>
          {flow && <p className="pt-2 text-sm text-muted-foreground">Sentences grouped under this journey (the code-managed version):</p>}
          <JourneyView journeyId={journeyId} {...shared} />
        </>
      )}
      {!inTree && !used.length && <p className="text-sm text-muted-foreground">No sentences yet.</p>}
    </div>
  );
}

function JourneyChanges({ journeyId, flow, editor }: Shared & { journeyId: string; flow?: Flow }) {
  const mine = useMemo(() => {
    const ids = new Set([...(flow?.uses?.responses ?? []),
      ...editor.tree.flatMap((d) => d.journeys.filter((j) => j.id === journeyId).flatMap((j) => j.steps.flatMap((s) => s.messages)))]);
    return editor.changes.filter((c) => (c.area === "journey" && c.id === journeyId) || (c.area === "message" && ids.has(c.id))
      || (c.area === "test" && editor.tests[c.id]?.journey === journeyId) || (c.area === "intent" && editor.intents[c.id]?.journey === journeyId));
  }, [editor, flow, journeyId]);
  if (!mine.length) return <p className="p-4 text-sm text-muted-foreground">Nothing in this journey differs from what is live.</p>;
  return (
    <ul className="divide-y rounded-md border text-sm">
      {mine.map((c, i) => (
        <li key={i} className="space-y-1 p-2">
          <p className="flex flex-wrap items-center gap-2"><Badge variant="outline">{human(c.area)}</Badge><code className="text-xs">{c.id}</code>
            {typeof c.after === "string" && c.area !== "message" && <span className="text-xs">{c.after}</span>}</p>
          {c.area === "message" && !c.translation_only && <p className="text-xs break-words"><span className="text-muted-foreground line-through">{String(c.before)}</span><br />{String(c.after)}</p>}
          {c.steps && <p className="text-xs text-muted-foreground">Steps added: {c.steps.added.join(", ") || "none"} · removed: {c.steps.removed.join(", ") || "none"} · changed: {c.steps.changed.join(", ") || "none"}</p>}
          {c.mode && <p className="text-xs">Who answers: {MODE_LABEL[c.mode[0]]?.name} → <b>{MODE_LABEL[c.mode[1]]?.name}</b></p>}
        </li>
      ))}
    </ul>
  );
}
