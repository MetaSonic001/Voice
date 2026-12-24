"use client";

// Work that is going on (embedded, waiting, speed, time left), and the review once an upload is done.
import { Pause, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { about, Bar, count } from "@/components/kb/parts";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { kb, type KbReview, type KbStatus } from "@/lib/api";

export function ProgressPanel({ status, onChanged }: { status: KbStatus; onChanged: () => void }) {
  const waiting = status.passages.waiting;
  const upload = status.uploads.find((u) => u.status === "started" && u.finished < u.total);
  if (!waiting && !upload) return null;
  const state = status.paused ? "Paused by you" : status.trouble ? "The search model does not answer; trying again" : status.waiting_for_call ? "Waiting while a call is going on"
    : status.seconds_left != null ? `${about(status.seconds_left)} left` : "Working out the time left…";
  return (
    <Card className="gap-3" aria-live="polite">
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-sm">
          <span className="mr-auto">Adding to the knowledge base: {state}</span>
          <Button size="sm" variant="outline" onClick={() => void kb.pause(!status.paused).then(onChanged)}>
            {status.paused ? <><Play /> Go on</> : <><Pause /> Pause</>}
          </Button>
        </CardTitle>
        <CardDescription>
          The most useful documents come first (rates, charges, questions, products; articles last){upload?.review_first ? ". They are used for answers only after your review." : ", and each is used for answers as soon as it is done."}{" "}
          You can close this page: the work goes on, also after a restart.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {upload && <Bar share={upload.finished / Math.max(1, upload.total)} label="Documents done" />}
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <Number label="documents done" value={upload ? `${count(upload.finished)} of ${count(upload.total)}` : "-"} />
          <Number label="passages waiting" value={count(waiting)} />
          <Number label={`words a second (${status.on})`} value={status.words_per_s ? count(Math.round(status.words_per_s)) : "-"} />
          <Number label="passages in use" value={count(status.passages.live)} />
        </dl>
        {status.now && <p className="truncate text-xs text-muted-foreground">Now: {status.now}</p>}
      </CardContent>
    </Card>
  );
}

function Number({ label, value }: { label: string; value: string }) {
  return <div><dd className="font-semibold tabular-nums">{value}</dd><dt className="text-xs text-muted-foreground">{label}</dt></div>;
}

export function ReviewPanel({ upload, onOpen, onChanged }: { upload: KbStatus["uploads"][number]; onOpen: (id: string) => void; onChanged: () => void }) {
  const [data, setData] = useState<KbReview | null>(null);
  const [closed, setClosed] = useState(true);
  useEffect(() => {
    setClosed(!upload.review_first && localStorage.getItem(`kb-reviewed-${upload.id}`) === "1");
    kb.review(upload.id).then(setData, () => setData(null));
  }, [upload.id, upload.review_first]);
  if (!data || closed) return null;
  const ready = data.versions.ready ?? 0;
  const done = () => { localStorage.setItem(`kb-reviewed-${upload.id}`, "1"); setClosed(true); };
  return (
    <Card className="gap-3">
      <CardHeader>
        <CardTitle className="text-sm">Review: {upload.name}</CardTitle>
        <CardDescription>
          {count(upload.finished)} documents are done.{" "}
          {ready > 0 ? `${count(ready)} wait for you and are not used for answers yet.` : "They are used for answers."}{" "}
          {data.findings.length ? "These are worth a look:" : "Nothing unusual was found. Try a few questions in the search box."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {data.findings.map((f) => (
          <details key={f.code} className="rounded-md border px-3 py-2">
            <summary className="cursor-pointer">{f.why} <span className="text-muted-foreground">({count(f.total)})</span></summary>
            <ul className="mt-2 max-h-56 space-y-1 overflow-y-auto text-xs">
              {f.documents.map((d) => (
                <li key={d.id}><button className="text-left underline underline-offset-4" onClick={() => onOpen(d.id)}>{d.title}</button>{d.error && <span className="text-muted-foreground"> · {d.error}</span>}</li>
              ))}
              {f.total > f.documents.length && <li className="text-muted-foreground">and {count(f.total - f.documents.length)} more</li>}
            </ul>
          </details>
        ))}
        <div className="flex justify-end">
          {ready > 0
            ? <Button onClick={() => void kb.putLive(upload.id).then((r) => { toast.success(`${count(r.live)} documents are now used for answers`); done(); onChanged(); }, (e) => toast.error((e as Error).message))}>Put {count(ready)} live</Button>
            : <Button variant="outline" onClick={done}>Mark as reviewed</Button>}
        </div>
      </CardContent>
    </Card>
  );
}
