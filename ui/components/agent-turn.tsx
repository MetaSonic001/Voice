"use client";

// How the Vaani agent made one turn, step by step: the model's header (department, language, @do and its arguments),
// what code decided, the task stack before and after, and each LLM call with the exact messages sent, what the model
// wrote and its reasoning summary. Shown in the console's answer details and on /calls (Evidence and timings).
import { ChevronDown } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api, type VaaniCall, type VaaniRecord, type VaaniTask } from "@/lib/api";

const box = "max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/50 p-2 font-mono text-[11px] leading-relaxed";

// For /calls: the record is loaded from the turn's trace when "Evidence and timings" opens.
export function AgentTurnFromTrace({ traceId }: { traceId: string }) {
  const [rec, setRec] = useState<VaaniRecord | null | undefined>(undefined);
  const [toV1, setToV1] = useState("");
  useEffect(() => {
    void api.trace(traceId).then((t) => { setRec(t.data.vaani ?? null); setToV1(t.data.vaani_to_v1 ?? t.data.tools_off ?? ""); })
      .catch(() => setRec(null));
  }, [traceId]);
  if (rec === undefined) return null;
  if (!rec) return toV1 ? <p className="text-muted-foreground">Handled by v1: {toV1}</p> : null;
  return <AgentTurn rec={rec} />;
}

export function AgentTurn({ rec }: { rec: VaaniRecord }) {
  const h = rec.header;
  const refiled = rec.filed_as && rec.filed_as !== rec.department;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1">
        <Badge variant="secondary">turn {rec.turn}</Badge>
        <Badge variant="secondary">{rec.department}{refiled ? ` (filed as ${rec.filed_as})` : ""}</Badge>
        <Badge variant="secondary">{rec.language}</Badge>
        <Badge variant="outline">decision: {rec.decision}</Badge>
        <Badge variant="outline">outcome: {rec.outcome}</Badge>
      </div>
      {rec.decision_reason && <p className="text-muted-foreground">Why: {rec.decision_reason}</p>}

      {h && (
        <Part title="What the model asked for (its header)">
          <p className="font-mono break-words">
            @dept {h.department || "-"}{h.other ? ` ${h.other}` : ""} · @lang {h.language || "-"}
            {h.capability ? <> · @do {h.capability} {JSON.stringify(h.args)}</> : " · no @do (the words are the answer)"}
            {h.cannot && " · @cannot"}{h.bad_args && " · arguments not readable"}
          </p>
          {rec.capability && typeof rec.capability === "object" && (
            <p className="mt-1 break-words text-muted-foreground">Code ran it: <span className="font-mono">{JSON.stringify(rec.capability)}</span></p>
          )}
          {rec.second_header && <p className="mt-1 text-muted-foreground">Second call&apos;s header: <span className="font-mono">{JSON.stringify(rec.second_header)}</span></p>}
        </Part>
      )}

      {(rec.tasks_before || rec.tasks_after) && (
        <Part title="Task stack (requests not finished)">
          <div className="grid gap-2 sm:grid-cols-2">
            <Stack label="When the turn started" tasks={rec.tasks_before ?? []} />
            <Stack label="When it ended" tasks={rec.tasks_after ?? []} />
          </div>
          {(rec.parked || rec.resumed) && (
            <p className="mt-1 text-muted-foreground">
              {rec.parked && <>The caller left an open {rec.parked} question for something else: it was parked. </>}
              {rec.resumed && <>Code asked the {rec.resumed} question again, word for word.</>}
            </p>
          )}
        </Part>
      )}

      {(rec.calls ?? []).map((c) => <Call key={c.call} c={c} first={rec.calls![0]} />)}
      {rec.calls && !rec.calls.some((c) => c.reasoning) && (
        <p className="text-muted-foreground">No reasoning summary on this turn (set LLM_REASONING_SUMMARY=auto to record it; Bedrock only).</p>
      )}

      {rec.passages_seen && rec.passages_seen.length > 0 && (
        <Part title="Passages the model read">
          {rec.passages_seen.map((p, i) => (
            <p key={i} className="break-words">
              [{i + 1}] <span className="text-muted-foreground">{p.from}</span> · {p.doc} › {p.section}
              {p.score != null && <span className="font-mono"> · {p.score}</span>}
              {p.note && <span className="block text-muted-foreground">code note: {p.note}</span>}
            </p>
          ))}
        </Part>
      )}
    </div>
  );
}

function Stack({ label, tasks }: { label: string; tasks: VaaniTask[] }) {
  return (
    <div className="rounded-md border p-2">
      <p className="mb-1 text-muted-foreground">{label}</p>
      {tasks.length === 0 ? <p className="text-muted-foreground">empty</p> : tasks.map((t, i) => (
        <div key={i} className="mb-1 break-words">
          <p><span className="font-medium">{t.capability}</span> · {t.status} · from turn {t.turn}{t.waiting_for ? ` · waits for: ${t.waiting_for}` : ""}</p>
          {Object.keys(t.args ?? {}).length > 0 && <p className="font-mono text-muted-foreground">args {JSON.stringify(t.args)}</p>}
          {Object.keys(t.pending ?? {}).length > 0 && <p className="font-mono text-muted-foreground">open question {JSON.stringify(t.pending)}</p>}
          {t.question && <p className="text-muted-foreground">asks again: “{t.question}”</p>}
        </div>
      ))}
    </div>
  );
}

function Call({ c, first }: { c: VaaniCall; first: VaaniCall }) {
  const u = c.usage;
  return (
    <Part title={`LLM call ${c.call}${c.call === 2 ? " (after code ran the capability)" : ""}`}>
      <p className="text-muted-foreground">
        {u.api ?? "-"} · first token {u.ttft_ms ?? "-"} ms · whole {u.latency_ms ?? "-"} ms · input {u.prompt_tokens ?? "-"}
        {" "}(cached {u.cache_read_tokens ?? 0}) · output {u.completion_tokens ?? "-"}{u.hedged ? ` · second copy sent, copy ${u.hedge_winner ?? "-"} won` : ""}
      </p>
      {c.reasoning && (
        <Fold label="Reasoning summary (the model's own account; not its raw reasoning)" open>
          <pre className={box}>{c.reasoning}</pre>
        </Fold>
      )}
      <Fold label={`Prompt sent (${c.call === 2 ? `call 1's ${first.sent} message(s) + ` : ""}${c.messages.length} message(s), system ${c.system_sha})`}>
        <SystemMessage c={c} />
        {c.messages.map((m, i) => (
          <div key={i} className="mt-2">
            <p className="mb-0.5 font-medium">{m.role === "user" ? "user (this turn: memory, holdings index, passages, last turns, the caller's words)" : m.role}</p>
            <pre className={box}>{m.content}</pre>
          </div>
        ))}
      </Fold>
      <Fold label="What the model wrote (header lines, then the words)" open>
        <pre className={box}>{c.output || "(nothing)"}</pre>
      </Fold>
    </Part>
  );
}

function SystemMessage({ c }: { c: VaaniCall }) {
  const [now, setNow] = useState<{ sha: string; text: string } | null>(null);
  const text = c.system ?? (now && now.sha === c.system_sha ? now.text : null);
  return (
    <Fold label={`system (the same every turn: rules, departments, capabilities, playbooks; ${c.system_chars.toLocaleString()} characters)`}>
      {text ? <pre className={box}>{text}</pre> : (
        <div className="space-y-1">
          <p className="text-muted-foreground">Kept by its fingerprint {c.system_sha} (the full text is on the call&apos;s first turn).</p>
          <Button size="sm" variant="outline" className="h-7" onClick={() => void api.systemPrompt().then(setNow)}>Load the current system message</Button>
          {now && now.sha !== c.system_sha && <p className="text-warning">The system message has changed since this turn (now {now.sha}).</p>}
        </div>
      )}
    </Fold>
  );
}

function Fold({ label, children, open = false }: { label: string; children: ReactNode; open?: boolean }) {
  return (
    <details className="group mt-1.5" open={open}>
      <summary className="cursor-pointer list-none text-foreground marker:hidden">
        <ChevronDown className="mr-1 inline size-3 transition-transform group-open:rotate-180" />{label}
      </summary>
      <div className="mt-1">{children}</div>
    </details>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <p className="mb-1 font-medium text-foreground">{title}</p>
      {children}
    </div>
  );
}
