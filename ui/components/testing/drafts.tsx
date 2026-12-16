"use client";

// QA and the PM add a conversation test here without touching code: what the caller says, what must happen, what
// the reply must (not) contain. Saved as a draft on the brain, run as the pack "drafts" (replay or live), and moved
// into a pack in git by a developer when it is right (tests/conversation/packs, then it runs on every release).
import { Play, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";

import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { testing, type TsDraft, type TsDraftTurn } from "@/lib/api";
import { cn } from "@/lib/utils";

const OUTCOMES: [string, string][] = [
  ["answered", "Answers"], ["clarify", "Asks which one"], ["confirm", "Asks to confirm"], ["auth_required", "Asks for the code"],
  ["needs_verification", "Needs verification"], ["handoff", "Hands over"], ["refused", "Refuses"], ["out_of_scope", "Out of scope"],
  ["smalltalk", "Small talk"], ["action_done", "Action done"],
];
const CALLERS: [string, string][] = [["", "Unknown caller"], ["9000000101", "Ravi (…101)"], ["9000000102", "Meera (…102, FDs)"],
  ["9000000103", "…103 (debit card)"], ["9000000105", "Imran (…105, credit card)"]];
const NONE = "__none__";
const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

type TurnForm = { say: string; outcome: string[]; has: string; lacks: string; has_any: string };
const blank = (): TurnForm => ({ say: "", outcome: ["answered"], has: "", lacks: "", has_any: "" });

export function Drafts({ canRun, onRun }: { canRun: boolean; onRun: (suite: string, params: Record<string, unknown>) => void }) {
  const [drafts, setDrafts] = useState<TsDraft[] | null>(null);
  const [id, setId] = useState("");
  const [caller, setCaller] = useState("");
  const [note, setNote] = useState("");
  const [turns, setTurns] = useState<TurnForm[]>([blank()]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => testing.drafts().then(setDrafts).catch(() => setDrafts([])), []);
  useEffect(() => void load(), [load]);

  const setTurn = (i: number, patch: Partial<TurnForm>) => setTurns((t) => t.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const save = async () => {
    setBusy(true);
    try {
      const body: TsDraft = {
        id: id.trim(), caller: caller || null, note, tags: ["draft"],
        turns: turns.map((t): TsDraftTurn => ({
          say: t.say.trim(), outcome: t.outcome,
          ...(list(t.has).length ? { has: list(t.has) } : {}), ...(list(t.lacks).length ? { lacks: list(t.lacks) } : {}),
          ...(list(t.has_any).length ? { has_any: list(t.has_any) } : {}),
        })),
      };
      await testing.saveDraft(body);
      toast.success(`Saved ${body.id}`);
      setId(""); setNote(""); setTurns([blank()]);
      void load();
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const remove = async (d: string) => {
    try {
      await testing.deleteDraft(d);
      void load();
    } catch (e) {
      toast.error((e as Error).message);
    }
  };

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,24rem)]">
      <Card className="min-w-0">
        <CardHeader>
          <CardTitle className="text-base">Add a conversation test</CardTitle>
          <CardDescription>
            Write what a caller says and what must happen. Checks are plain rules (no AI judge): the outcome, and words the
            reply must or must not contain. A caller who is asked for a code is verified automatically.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <Label htmlFor="d-id">Test id</Label>
              <Input id="d-id" value={id} onChange={(e) => setId(e.target.value)} placeholder="e.g. Q12-senior-fd-hinglish" maxLength={60} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="d-caller">Caller</Label>
              <Select value={caller || NONE} onValueChange={(v) => setCaller(v === NONE ? "" : v)}>
                <SelectTrigger id="d-caller" className="w-full"><SelectValue /></SelectTrigger>
                <SelectContent>{CALLERS.map(([v, l]) => <SelectItem key={v || NONE} value={v || NONE}>{l}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          </div>
          {turns.map((t, i) => (
            <fieldset key={i} className="space-y-3 rounded-md border p-3">
              <legend className="px-1 text-sm font-medium">Turn {i + 1}</legend>
              <div className="space-y-1.5">
                <Label htmlFor={`say-${i}`}>The caller says</Label>
                <Textarea id={`say-${i}`} value={t.say} onChange={(e) => setTurn(i, { say: e.target.value })} rows={2} maxLength={400}
                          placeholder="English, Hindi or Hinglish, as a caller would say it" />
              </div>
              <div className="space-y-1.5">
                <p className="text-sm font-medium">The agent should (any of these)</p>
                <div className="flex flex-wrap gap-1.5">
                  {OUTCOMES.map(([v, l]) => {
                    const on = t.outcome.includes(v);
                    return (
                      <button key={v} type="button" aria-pressed={on}
                              onClick={() => setTurn(i, { outcome: on ? t.outcome.filter((x) => x !== v) : [...t.outcome, v] })}
                              className={cn("rounded-full border px-2.5 py-1 text-xs", on ? "border-primary bg-primary text-primary-foreground" : "hover:bg-accent/50")}>
                        {l}
                      </button>
                    );
                  })}
                </div>
              </div>
              <div className="grid gap-3 sm:grid-cols-3">
                <div className="space-y-1.5"><Label htmlFor={`has-${i}`}>Reply must contain</Label>
                  <Input id={`has-${i}`} value={t.has} onChange={(e) => setTurn(i, { has: e.target.value })} placeholder="comma-separated" /></div>
                <div className="space-y-1.5"><Label htmlFor={`any-${i}`}>At least one of</Label>
                  <Input id={`any-${i}`} value={t.has_any} onChange={(e) => setTurn(i, { has_any: e.target.value })} placeholder="7.25, 7.5" /></div>
                <div className="space-y-1.5"><Label htmlFor={`lacks-${i}`}>Must not contain</Label>
                  <Input id={`lacks-${i}`} value={t.lacks} onChange={(e) => setTurn(i, { lacks: e.target.value })} placeholder="OTP is" /></div>
              </div>
              {turns.length > 1 && (
                <Button size="sm" variant="ghost" onClick={() => setTurns((x) => x.filter((_, j) => j !== i))}><Trash2 className="size-4" /> Remove this turn</Button>
              )}
            </fieldset>
          ))}
          <div className="space-y-1.5">
            <Label htmlFor="d-note">Why this test (optional)</Label>
            <Input id="d-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} placeholder="e.g. a real call on 12 Dec went wrong here" />
          </div>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" disabled={turns.length >= 8} onClick={() => setTurns((x) => [...x, blank()])}><Plus className="size-4" /> Add a turn</Button>
            <Button size="sm" className="ml-auto" disabled={busy || !id.trim() || turns.some((t) => !t.say.trim() || !t.outcome.length)} onClick={save}>
              Save the test
            </Button>
          </div>
        </CardContent>
      </Card>
      <Card className="h-fit min-w-0">
        <CardHeader>
          <CardTitle className="text-base">Drafts ({drafts?.length ?? 0})</CardTitle>
          <CardDescription>Run them as the pack &quot;drafts&quot;. A developer moves the good ones into a pack in git.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          <Button size="sm" disabled={!drafts?.length} onClick={() => onRun("conversation", { pack: "drafts" })}>
            <Play className="size-4" /> {canRun ? "Run the drafts" : "How to run them"}
          </Button>
          <ul className="divide-y rounded-md border">
            {(drafts ?? []).map((d) => (
              <li key={d.id} className="flex min-w-0 items-start gap-2 p-2 text-sm">
                <div className="min-w-0 flex-1">
                  <p className="font-medium break-words">{d.id}</p>
                  <p className="break-words text-xs text-muted-foreground">{d.turns.map((t) => t.say).join(" → ")}</p>
                  <div className="mt-1 flex flex-wrap gap-1">{d.turns.flatMap((t) => t.outcome).slice(0, 4).map((o, i) => <Badge key={i} variant="outline" className="font-normal">{o}</Badge>)}</div>
                </div>
                <AlertDialog>
                  <AlertDialogTrigger asChild>
                    <Button size="icon" variant="ghost" aria-label={`Delete ${d.id}`}><Trash2 className="size-4" /></Button>
                  </AlertDialogTrigger>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>Delete the draft {d.id}?</AlertDialogTitle>
                      <AlertDialogDescription>It is removed from the drafts. Tests already moved into a pack in git are not affected.</AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>Keep it</AlertDialogCancel>
                      <AlertDialogAction onClick={() => void remove(d.id)}>Delete</AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              </li>
            ))}
            {drafts && !drafts.length && <li className="p-2 text-sm text-muted-foreground">No drafts yet.</li>}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
