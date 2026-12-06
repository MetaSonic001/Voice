"use client";

// Pipecat call: the same agent (same brain, rules, keypad, desk, audit), heard through the Pipecat voice engine
// (pipecat/, port 8100) instead of the built-in one. Pick how turns end, how interruptions work and the noise filter,
// call, and compare the timings with the Test console. Every call is saved under Call audit like any other.
import { Activity, AudioLines, KeyRound, Mic, MicOff, PanelRight, Phone, PhoneOff, Send, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { fmtMs } from "@/components/labels";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { api, type Auth, type Caller } from "@/lib/api";
import { PipecatCall, type PipecatEvent, type PipecatModes, pipecatHealth } from "@/lib/pipecat-call";
import { cn } from "@/lib/utils";

type Line = { role: "user" | "agent" | "note"; text: string; via?: string; outcome?: string; traceId?: string };
type Metric = Record<string, number | string | null | undefined>;

const CHOICES: { key: keyof PipecatModes; label: string; options: [string, string][] }[] = [
  { key: "turn_mode", label: "End of turn", options: [["smart_turn", "Smart Turn v3 (audio model)"], ["silence", "Silence (700 ms, like built-in)"], ["sarvam_vad", "Sarvam's own VAD"]] },
  { key: "barge_in", label: "Interruptions", options: [["classify", "Check first (duck, then decide)"], ["pipecat", "Stop at once (Pipecat default)"]] },
  { key: "noise_filter", label: "Noise filter", options: [["none", "None (browser only)"], ["rnnoise", "RNNoise"], ["hush", "Hush (needs review)"], ["krisp", "Krisp (licence)"]] },
  { key: "stt_provider", label: "Speech-to-text", options: [["sarvam", "Sarvam streaming"], ["sarvam_http", "Sarvam per utterance"], ["groq", "Groq Whisper"]] },
];
const DEFAULT_MODES: PipecatModes = { turn_mode: "smart_turn", barge_in: "classify", noise_filter: "none", stt_provider: "sarvam" };
const EVENT_TEXT: Record<string, (e: PipecatEvent) => string> = {
  barge_in_check: (e) => `Heard "${e.text || "…"}" while talking → ${e.verdict}`,
  speech_ignored: (e) => `Ignored speech (${e.reason})`,
  interrupted: () => "Agent stopped: caller interrupted",
  waiting_for_more: () => "Sounds unfinished: waiting for the rest",
  handoff: (e) => (e.status === "active" ? `${e.agent} from the bank joined` : `On hold for the ${e.name} team`),
};

export default function PipecatPage() {
  const [callers, setCallers] = useState<Caller[]>([]);
  const [caller, setCaller] = useState("");
  const [language, setLanguage] = useState("en");
  const [modes, setModes] = useState<PipecatModes>(DEFAULT_MODES);
  const [service, setService] = useState<"checking" | "up" | "down">("checking");
  const [live, setLive] = useState(false);
  const [muted, setMuted] = useState(false);
  const [sessionId, setSessionId] = useState("");
  const [lines, setLines] = useState<Line[]>([]);
  const [interim, setInterim] = useState("");
  const [events, setEvents] = useState<{ at: string; text: string }[]>([]);
  const [metrics, setMetrics] = useState<Metric[]>([]);
  const [auth, setAuth] = useState<Auth | null>(null);
  const [verifiedAs, setVerifiedAs] = useState("");
  const [code, setCode] = useState("");
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const call = useRef<PipecatCall | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    void api.callers().then((c) => { setCallers(c); setCaller((v) => v || c[0]?.mobile || ""); }).catch(() => undefined);
    void pipecatHealth().then((h) => {
      setService(h ? "up" : "down");
      if (h?.modes) setModes((m) => ({ ...m, turn_mode: String(h.modes.turn_mode), barge_in: String(h.modes.barge_in),
                                       noise_filter: String(h.modes.noise_filter), stt_provider: String(h.modes.stt) }));
    });
    return () => call.current?.stop();
  }, []);
  useEffect(() => { bottom.current?.scrollIntoView({ block: "end" }); }, [lines, interim]);

  const note = (t: string) => setEvents((prev) => [{ at: new Date().toLocaleTimeString(), text: t }, ...prev].slice(0, 60));

  const onEvent = useCallback((e: PipecatEvent) => {
    switch (e.type) {
      case "session": setSessionId(String(e.session_id)); break;
      case "interim": setInterim(String(e.text ?? "")); break;
      case "user": setInterim(""); setLines((p) => [...p, { role: "user", text: String(e.text), via: "Pipecat call" }]); break;
      case "agent_text": setLines((p) => [...p, { role: "agent", text: String(e.text), outcome: e.phrase ? String(e.phrase) : undefined }]); break;
      case "reply_done": setLines((p) => {
        const i = p.findLastIndex((l) => l.role === "agent");
        return i < 0 ? p : p.map((l, j) => (j === i ? { ...l, outcome: String(e.outcome), traceId: String(e.trace_id) } : l));
      }); break;
      case "auth": {
        const a = e as unknown as Auth;
        setAuth(a);
        if (a.status === "verified" && a.name) setVerifiedAs(String(a.name));
        break;
      }
      case "turn_metrics": setMetrics((p) => [e as Metric, ...p].slice(0, 12)); break;
      case "end": setLive(false); note(`Call ended: ${e.reason}`); break;
      case "mic": note(`Microphone: echo cancellation ${e.echo_cancellation ? "on" : "off"}, noise suppression ${e.noise_suppression ? "on" : "off"}`); break;
      default: if (EVENT_TEXT[e.type]) note(EVENT_TEXT[e.type](e));
    }
  }, []);

  async function toggleCall() {
    if (live) {
      call.current?.stop();
      setLive(false);
      return;
    }
    setError(""); setLines([]); setEvents([]); setMetrics([]); setAuth(null); setVerifiedAs(""); setInterim(""); setSessionId("");
    const c = new PipecatCall(onEvent);
    call.current = c;
    try {
      await c.start({ callerNumber: caller || null, language, modes });
      setLive(true);
    } catch (e) {
      setError(`Pipecat call: ${(e as Error).message}. Is the Pipecat service running (pipecat: python -m voice_agent) and the brain?`);
    }
  }

  function submitCode() {
    if (code.length !== 6) return;
    call.current?.code(code);
    setCode("");
  }

  function sendText() {
    if (!text.trim() || !live) return;
    call.current?.text(text.trim());
    setText("");
  }

  const needsCode = auth && ["otp_sent", "invalid", "expired"].includes(auth.status);
  const side = (
    <>
      <Card className="gap-3">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-sm"><AudioLines className="size-4" /> Pipecat voice engine</CardTitle>
          <CardDescription>
            {service === "up" ? <span className="text-success">Service running</span>
              : service === "down" ? <span className="text-destructive">Service not reachable (port 8100)</span> : "Checking…"}
            {" · "}same brain, rules and audit as the Test console
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {CHOICES.map(({ key, label, options }) => (
            <div key={key} className="space-y-1">
              <Label className="text-xs text-muted-foreground">{label}</Label>
              <Select value={modes[key]} onValueChange={(v) => setModes((m) => ({ ...m, [key]: v }))} disabled={live}>
                <SelectTrigger className="w-full bg-background" aria-label={label}><SelectValue /></SelectTrigger>
                <SelectContent>{options.map(([v, l]) => <SelectItem key={v} value={v}>{l}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          ))}
          <p className="text-xs text-muted-foreground">Changes apply to the next call.</p>
        </CardContent>
      </Card>
      <Card className="gap-3">
        <CardHeader><CardTitle className="text-sm">Turn timings</CardTitle>
          <CardDescription>End of speech → decision (endpoint), → words ready (STT), → first audio (voice-to-voice).</CardDescription></CardHeader>
        <CardContent>
          {metrics.length === 0 ? <p className="text-xs text-muted-foreground">No spoken turns yet.</p> : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-muted-foreground"><tr><th className="text-left font-normal">Input</th><th className="text-right font-normal">Endpoint</th><th className="text-right font-normal">STT</th><th className="text-right font-normal">Voice-to-voice</th></tr></thead>
                <tbody>{metrics.map((m, i) => (
                  <tr key={i} className="border-t"><td className="py-1">{String(m.input)}</td><td className="text-right">{fmtMs(m.endpoint_ms as number)}</td>
                    <td className="text-right">{fmtMs(m.stt_ms as number)}</td><td className="text-right font-medium">{fmtMs(m.voice_to_voice_ms as number)}</td></tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
      <Card className="gap-3">
        <CardHeader><CardTitle className="flex items-center gap-2 text-sm"><Activity className="size-4" /> What the engine decided</CardTitle></CardHeader>
        <CardContent>
          {events.length === 0 ? <p className="text-xs text-muted-foreground">Interruptions, ignored noise and waits show here.</p> : (
            <ul className="space-y-1 text-xs">{events.map((e, i) => (
              <li key={i} className="flex gap-2"><span className="shrink-0 text-muted-foreground tabular-nums">{e.at}</span><span className="min-w-0 break-words">{e.text}</span></li>
            ))}</ul>
          )}
        </CardContent>
      </Card>
    </>
  );

  return (
    <main className="mx-auto flex max-w-[1400px] flex-col gap-3 p-3 sm:p-4 lg:h-[calc(100dvh-3.5rem)]">
      <div className="flex flex-wrap items-center gap-2">
        <Select value={caller} onValueChange={setCaller} disabled={live}>
          <SelectTrigger className="w-full bg-background sm:w-64" aria-label="Calling from"><SelectValue placeholder="Choose a test caller" /></SelectTrigger>
          <SelectContent>{callers.map((c) => <SelectItem key={c.mobile} value={c.mobile}>{c.name} · {c.mobile}</SelectItem>)}</SelectContent>
        </Select>
        <Select value={language} onValueChange={setLanguage} disabled={live}>
          <SelectTrigger className="w-32 bg-background" aria-label="Greeting language"><SelectValue /></SelectTrigger>
          <SelectContent><SelectItem value="en">English</SelectItem><SelectItem value="hi">Hindi</SelectItem></SelectContent>
        </Select>
        <Button variant={live ? "destructive" : "default"} onClick={() => void toggleCall()} disabled={service === "down" && !live}>
          {live ? <><PhoneOff /> End call</> : <><Phone /> Call through Pipecat</>}
        </Button>
        {live && (
          <Button variant={muted ? "secondary" : "outline"} onClick={() => { setMuted(!muted); call.current?.setMuted(!muted); }} aria-pressed={muted}>
            {muted ? <><MicOff /> Unmute</> : <><Mic /> Mute</>}
          </Button>
        )}
        <div className="ml-auto flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
          {live && <Badge className="gap-1.5 bg-destructive text-white"><span className="size-1.5 animate-pulse rounded-full bg-white" /> Live</Badge>}
          {verifiedAs && <Badge variant="outline" className="border-success/40 text-success"><ShieldCheck /> <span className="max-w-32 truncate">{verifiedAs}</span></Badge>}
          {sessionId && <Link href={`/calls?id=${sessionId}`} className="hidden whitespace-nowrap hover:text-foreground hover:underline md:inline">Call {sessionId.slice(0, 8)} · audit →</Link>}
          <Sheet>
            <SheetTrigger asChild><Button variant="outline" size="sm" className="bg-background lg:hidden"><PanelRight /> Details</Button></SheetTrigger>
            <SheetContent className="w-[min(22rem,100vw)] gap-0 overflow-y-auto">
              <SheetHeader className="border-b"><SheetTitle>Pipecat call</SheetTitle><SheetDescription>Engine settings, timings and decisions</SheetDescription></SheetHeader>
              <div className="space-y-3 p-3">{side}</div>
            </SheetContent>
          </Sheet>
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertDescription className="flex flex-wrap items-center gap-2">
            <span className="mr-auto min-w-0 break-words">{error}</span>
            <Button size="sm" variant="ghost" onClick={() => setError("")}>Dismiss</Button>
          </AlertDescription>
        </Alert>
      )}

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Card className="flex min-h-[60dvh] min-w-0 flex-col gap-0 overflow-hidden py-0 lg:min-h-0">
          <div className="flex min-w-0 items-center gap-3 border-b px-4 py-2.5">
            <p className="shrink-0 text-sm font-medium">Conversation</p>
            <p className="ml-auto min-w-0 truncate text-xs text-muted-foreground">WebRTC · {modes.turn_mode} · {modes.barge_in} · {modes.noise_filter}</p>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
            <div className="mx-auto max-w-3xl space-y-3 p-3 sm:p-4">
              {lines.length === 0 && !live && (
                <p className="mx-auto max-w-lg py-8 text-center text-sm text-muted-foreground">
                  Press <b>Call through Pipecat</b> and speak. Try interrupting the agent, saying &quot;haan&quot; while it talks,
                  or pausing mid-sentence. The side panel (<b>Details</b> on small screens) shows what the engine decided and how long each step took.
                </p>
              )}
              {lines.map((l, i) => l.role === "note"
                ? <p key={i} className="text-center text-xs text-muted-foreground">{l.text}</p>
                : (
                  <div key={i} className={cn("flex", l.role === "user" ? "justify-end" : "justify-start")}>
                    <div className="max-w-[88%] min-w-0 space-y-1 sm:max-w-[75%]">
                      <div className={cn("w-fit max-w-full rounded-2xl px-4 py-2.5 text-sm leading-relaxed [overflow-wrap:anywhere]",
                                         l.role === "user" ? "ml-auto rounded-br-sm bg-primary text-primary-foreground" : "rounded-bl-sm border bg-card")}>{l.text}</div>
                      {l.role === "agent" && (l.outcome || l.traceId) && (
                        <p className="px-1 text-xs text-muted-foreground">{l.outcome}{l.traceId && <> · <Link className="underline" href={`/calls?id=${sessionId}`}>audit</Link></>}</p>
                      )}
                    </div>
                  </div>
                ))}
              {interim && <p className="text-right text-sm text-muted-foreground italic [overflow-wrap:anywhere]">{interim}…</p>}
              <div ref={bottom} />
            </div>
          </div>
          <div className="space-y-2 border-t bg-card p-2 sm:p-3">
            {needsCode && (
              <form className="flex flex-wrap items-center gap-2 rounded-md border border-primary/30 bg-secondary/60 p-2 text-sm"
                    onSubmit={(e) => { e.preventDefault(); submitCode(); }}>
                <KeyRound className="size-4 shrink-0" />
                <Label htmlFor="pc-otp" className="block min-w-0 flex-1 basis-48 text-xs font-normal">
                  Keypad: enter the code sent to {auth?.masked_mobile}
                  {auth?.simulated_sms && !verifiedAs && <span className="block font-mono break-words text-muted-foreground">Test phone (simulated SMS): {auth.simulated_sms}</span>}
                </Label>
                <Input id="pc-otp" value={code} inputMode="numeric" autoComplete="one-time-code" maxLength={6} type="password"
                       placeholder="6 digits" className="h-8 w-28 bg-background" onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
                <Button type="submit" size="sm" disabled={code.length !== 6 || !live}>Enter</Button>
              </form>
            )}
            <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); sendText(); }}>
              <Textarea value={text} onChange={(e) => setText(e.target.value)} rows={1} disabled={!live} aria-label="Type during the call"
                        placeholder={live ? "Type during the call…" : "Start a call to type or speak"} className="max-h-40 min-h-9 flex-1 resize-none py-2"
                        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); sendText(); } }} />
              <Button type="submit" size="icon" disabled={!live || !text.trim()} aria-label="Send"><Send /></Button>
            </form>
          </div>
        </Card>
        <aside className="hidden min-h-0 flex-col gap-4 overflow-y-auto lg:flex">{side}</aside>
      </div>
    </main>
  );
}
