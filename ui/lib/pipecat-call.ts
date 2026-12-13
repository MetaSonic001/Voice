// A live call through the Pipecat voice engine (served by the brain under /api/v1/pipecat), over plain browser WebRTC.
//
// Unlike the built-in engine's WebSocket call (live-call.ts), audio travels as a real WebRTC media stream:
// - the microphone goes out with the browser's own echo cancellation, noise suppression and gain control, and
//   Chrome's echo canceller works directly on the agent's voice (it arrives over a real peer connection), so no
//   loopback trick is needed;
// - Opus, jitter buffering and packet-loss handling come from WebRTC itself;
// - a data channel carries the events (transcripts, agent text, keypad, barge-in checks, timings) and our
//   messages to the service (keypad code, typed text, hang-up).
// No client library: RTCPeerConnection + one POST with the offer. The engine lives in the brain, at the same address as the API.

import { API, sessionToken } from "./api";

export type PipecatEvent = { type: string; [key: string]: unknown };
export type PipecatModes = { turn_mode?: string; barge_in?: string; noise_filter?: string; stt_provider?: string };

const PIPECAT_URL = `${API}/v1/pipecat`;

export async function pipecatHealth(): Promise<{ status: string; modes: Record<string, unknown>; live_calls: number } | null> {
  try {
    const r = await fetch(`${PIPECAT_URL}/health`, { cache: "no-store" });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

export class PipecatCall {
  private pc?: RTCPeerConnection;
  private dc?: RTCDataChannel;
  private stream?: MediaStream;
  private audio?: HTMLAudioElement;
  private ping?: ReturnType<typeof setInterval>;
  sessionId = "";

  constructor(private onEvent: (event: PipecatEvent) => void) {}

  async start(opts: { callerNumber: string | null; language: string; modes: PipecatModes; sessionId?: string }) {
    try {
      await this.open(opts);
    } catch (err) {
      this.stop();
      throw err;
    }
  }

  private async open({ callerNumber, language, modes, sessionId }: { callerNumber: string | null; language: string; modes: PipecatModes; sessionId?: string }) {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    const track = this.stream.getAudioTracks()[0];
    const s = track.getSettings();
    this.onEvent({ type: "mic", echo_cancellation: s.echoCancellation, noise_suppression: s.noiseSuppression, auto_gain: s.autoGainControl });

    const pc = new RTCPeerConnection({ iceServers: [] }); // same machine or LAN: host candidates are enough
    this.pc = pc;
    pc.addTransceiver(track, { direction: "sendrecv" });
    pc.ontrack = (e) => {
      const audio = new Audio();
      audio.autoplay = true;
      audio.srcObject = e.streams[0] ?? new MediaStream([e.track]);
      this.audio = audio;
      void audio.play().catch(() => undefined);
    };
    pc.onconnectionstatechange = () => {
      this.onEvent({ type: "connection", state: pc.connectionState });
      if (["failed", "closed"].includes(pc.connectionState)) this.onEvent({ type: "end", reason: pc.connectionState });
    };
    const dc = pc.createDataChannel("events", { ordered: true });
    this.dc = dc;
    dc.onmessage = (e) => {
      try {
        this.onEvent(JSON.parse(e.data));
      } catch { /* not ours */ }
    };
    dc.onopen = () => {
      this.ping = setInterval(() => { if (dc.readyState === "open") dc.send("ping"); }, 1000); // the service's liveness check
    };

    await pc.setLocalDescription(await pc.createOffer());
    await waitForIce(pc);
    const r = await fetch(`${PIPECAT_URL}/offer`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        sdp: pc.localDescription!.sdp, type: "offer",
        request_data: { caller_number: callerNumber, language, modes, session_id: sessionId,
                        session_token: sessionId ? sessionToken(sessionId) : undefined }, // session: continue the console's (its token proves it is ours)
      }),
    });
    if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `${r.status} ${r.statusText}`);
    const answer = await r.json();
    this.sessionId = answer.session_id;
    this.onEvent({ type: "session", session_id: answer.session_id, modes: answer.modes });
    await pc.setRemoteDescription({ type: answer.type, sdp: answer.sdp });
  }

  private send(message: object) {
    if (this.dc?.readyState === "open") this.dc.send(JSON.stringify(message));
  }

  /** A keypad code: to the service, then straight to the brain's check (never speech-to-text, the AI or logs). */
  code(code: string) { this.send({ type: "otp", code }); }

  text(text: string) { this.send({ type: "text", text }); }

  setMuted(muted: boolean) { this.stream?.getAudioTracks().forEach((t) => { t.enabled = !muted; }); }

  // The same names as LiveCall (live-call.ts), so the Test console can use either engine.
  sendCode(c: string) { this.code(c); }

  sendText(t: string) { this.text(t); }

  setFocus(_on: boolean) { /* the built-in engine's voice gate; Pipecat uses its noise filter setting instead */ }

  stop() {
    this.send({ type: "end" });
    if (this.ping) clearInterval(this.ping);
    this.stream?.getTracks().forEach((t) => t.stop());
    this.dc?.close();
    this.pc?.close();
    if (this.audio) this.audio.srcObject = null;
    this.pc = this.dc = this.stream = this.audio = undefined;
  }
}

function waitForIce(pc: RTCPeerConnection, timeoutMs = 2000): Promise<void> {
  if (pc.iceGatheringState === "complete") return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => { pc.removeEventListener("icegatheringstatechange", check); resolve(); };
    const check = () => { if (pc.iceGatheringState === "complete") done(); };
    pc.addEventListener("icegatheringstatechange", check);
    setTimeout(done, timeoutMs);
  });
}
    