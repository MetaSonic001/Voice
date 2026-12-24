// Thin client for the brain API (FastAPI). NEXT_PUBLIC_API_URL is the brain's address (default 127.0.0.1:8000).
// "/" means the brain is on the same address as these pages: on AWS the load balancer sends /api/* to the brain.
// Every API route is under /api (brain/app/main.py API_PREFIX), so calls go to <address>/api/v1/...

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";
const BRAIN = API_URL === "/" ? "" : API_URL.replace(/\/+$/, "");
export const API = `${BRAIN}/api`;
const sessionTokens = new Map<string, string>();
export const sessionToken = (id: string) => sessionTokens.get(id) ?? "";

export type Auth = {
  status: string; // otp_sent | need_mobile | not_registered | verified | invalid | expired | locked | ...
  masked_mobile?: string | null;
  attempts_left?: number;
  simulated_sms?: string; // dev only (OTP_DELIVERY=simulated)
  name?: string;
};

export type Citation = { marker?: number; chunk_id?: string; document?: string; section?: string; snippet?: string;
  effective_from?: string | null; source?: string; fields?: string[] };

export type Reply = {
  trace_id: string;
  outcome: string;
  intent: string;
  language: string;
  answer: string;
  route?: string | null;
  reason?: string | null;
  citations: Citation[];
  timings: Record<string, number | null>;
  auth?: Auth | null;
  handoff?: HandoffRef | null;
};

export type HandoffRef = { id: string; department: string; name: string };

export type Caller = { name: string; mobile: string; accounts: number; fd: boolean; loan: boolean; debit_card: boolean;
  credit_card: boolean; scenario?: string | null };

export type VoiceTurn = {
  transcript: string;
  stt_language?: string | null;
  outcome: string;
  answer?: string;
  language?: string;
  trace_id?: string;
  timings: Record<string, number | null>;
  citations?: Citation[];
  auth?: Auth | null;
  audio_wav_base64: string | null;
};

function headers(json = true): HeadersInit {
  const h: Record<string, string> = {};
  if (json) h["content-type"] = "application/json";
  return h;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let sessionId = path.match(/\/(?:sessions|auth|handoffs)\/([0-9a-f-]{36})(?:[/?]|$)/i)?.[1];
  if (typeof init?.body === "string") {
    try {
      sessionId = (JSON.parse(init.body) as { session_id?: string } | null)?.session_id ?? sessionId;
    } catch { /* The body is not JSON. */ }
  } else if (init?.body instanceof FormData) {
    sessionId = String(init.body.get("session_id") ?? sessionId ?? "");
  }
  const requestHeaders = new Headers(init?.headers);
  const token = sessionId ? sessionToken(sessionId) : "";
  if (token) requestHeaders.set("x-session-token", token);
  const res = await fetch(API + path, { ...init, headers: requestHeaders });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail ? String(body.detail) : `HTTP ${res.status}`);
  return body as T;
}

const post = <T,>(path: string, data: unknown) => call<T>(path, { method: "POST", headers: headers(), body: JSON.stringify(data) });

// The stored record of one answer (GET /v1/traces/{id}): what the AI received, how it understood it, what was
// found, the checks, and every timing.
export type Trace = {
  id: string;
  question: string; // as sent onward: masked
  answer: string;
  outcome: string;
  intent: string;
  language: string;
  total_ms: number;
  data: {
    understanding?: { language: string; intent: string; standalone_question: string; search_query_en: string; personal?: Record<string, unknown> };
    retrieval?: { reranked: { section: string; rerank_score: number | null; dense_rank: number | null; keyword_rank: number | null; snippet: string; chunk_id: string }[] };
    context_chunk_ids?: string[];
    checks?: { sentence: string; markers: number[]; unsupported_numbers: string[] }[];
    personal?: { query: Record<string, unknown>; fields: string[] };
    timings?: Record<string, number | null>;
    voice?: Record<string, number | null>;
    reason?: string | null;
    error?: string;
    feedback?: { verdict: string; note: string };
    models?: Record<string, string>;
    phrases?: string[]; // ids of the catalogue sentences used in this reply ("Why this was said")
    journey?: { journey?: string; engine?: string; mode?: string; reason?: string; waiting_for?: string; capabilities?: string[];
      trace?: TraceStep[]; };
    vaani?: VaaniRecord; // how the Vaani agent made this turn (absent on v1 turns)
    vaani_to_v1?: string; // why Vaani handed this turn to v1
    tools_off?: string; // AGENT_TOOLS=off: the step v1 handed to a person instead
  };
};

// ── Vaani: one turn as the agent made it (brain/app/agent/turn.py `trace`) ──
export type VaaniTask = { capability: string; status: string; turn: number; args: Record<string, unknown>;
  waiting_for?: string | null; question: string; pending: Record<string, unknown> };
export type VaaniCall = {
  call: number; // 1 = the turn's call; 2 = after a capability ran (call 1's messages + the ones listed)
  system_sha: string; system_chars: number; system?: string; // the full system text only when it changed
  sent: number; messages: { role: string; content: string }[]; output: string; reasoning: string | null;
  usage: { api?: string; ttft_ms?: number; latency_ms?: number; prompt_tokens?: number; cache_read_tokens?: number;
    completion_tokens?: number; hedged?: boolean; hedge_winner?: number | null };
};
export type VaaniRecord = {
  engine: string; department: string; filed_as: string; decision: string; decision_reason: string; outcome: string;
  language: string; turn: number; capability: Record<string, unknown> | string | null;
  header?: { department: string; other: string | null; language: string | null; capability: string | null;
    args: Record<string, unknown>; bad_args: boolean; cannot: boolean };
  tasks_before?: VaaniTask[]; tasks_after?: VaaniTask[]; parked?: string | null; resumed?: string | null;
  calls?: VaaniCall[]; second_header?: Record<string, unknown> | null;
  passages_seen?: { from: string; doc: string; section: string; score: number | null; note: string }[];
  dropped?: { why: string }[];
};

// ── Knowledge base ──
export type Doc = {
  id: string;
  title: string;
  category: string | null;
  purpose: "knowledge" | "data";
  enabled: boolean;
  current_version: number | null;
  file_type: string | null;
  filename: string | null;
  effective_from: string | null;
  options: { sheets?: string[]; as_is?: boolean } | null;
  source?: string | null;
  tags?: { doc_type?: string; offer_until?: string } | null;
  chunks: number;
  latest_status: string; // queued | processing | indexed | failed | superseded
  updated_at: string;
};
export type DocVersion = {
  version_no: number; filename: string; file_type: string; size_bytes: number; status: string; error: string | null;
  effective_from: string | null; options: { sheets?: string[]; as_is?: boolean } | null; report: Record<string, unknown> | null; created_at: string; chunks: number;
};
export type DocDetail = Doc & { searchable: boolean; versions: DocVersion[] };
export type Chunk = { id: string; ordinal: number; kind: string; section_path: string; text: string; word_count: number; active: boolean };
export type SearchHit = { section: string; document: string; rerank_score: number | null; dense_rank: number | null; keyword_rank: number | null; text: string; chunk_id: string };

export type KbKind = { id: string; name: string; weight: number };
export type KbState = "live" | "pending" | "ready" | "failed" | "off" | "stored";
export type KbRow = Doc & { state: KbState; kind: string; error: string | null };
export type KbUploadState = "receiving" | "checking" | "decide" | "adding" | "started" | "failed";
export type KbStatus = {
  documents: Partial<Record<KbState, number>>;
  passages: { live: number; waiting: number; ready_in_work: number };
  words_waiting: number; words_per_s: number | null; seconds_left: number | null; now: string | null;
  paused: boolean; waiting_for_call: boolean; trouble: string; step: string; on: "GPU" | "CPU";
  uploads: { id: string; name: string; status: KbUploadState; error: string | null; review_first: boolean; created_at: string; total: number; finished: number }[];
};
export type KbDecision = "use" | "separate" | "leave";
export type KbFile = {
  id: string; path: string; size_bytes: number; status: string; reason: string | null; decision: KbDecision | null; as_is: boolean; document_id: string | null;
  plan: { title?: string; kind?: string; passages?: number; to_embed?: number; question?: string; replaces?: { id: string; title: string };
    suggestion?: { code: string; why: string }; valid_from?: string | null };
};
export type KbGroup = { kind: string; folder: string; files: number; left_out: number; passages: number; to_embed: number; words: number;
  words_chosen: number; to_embed_chosen: number };
export type KbUpload = {
  id: string; name: string; status: KbUploadState; error: string | null; review_first: boolean; statuses: Record<string, number>; groups: KbGroup[];
  questions: Pick<KbFile, "id" | "path" | "plan" | "decision">[]; new_versions: number; words_per_s: number;
  suggestions: { code: string; files: number; example: string; left_out: number; words: number }[];
};
export type KbCleaning = { count: number; lines: { text: string; why: string }[] };
export type KbPreview = { title: string; count: number; removed_count: number; passages: { section_path: string; text: string }[]; removed: { text: string; why: string }[] };
export type KbReview = { findings: { code: string; why: string; total: number; documents: { id: string; title: string; error: string | null }[] }[]; versions: Record<string, number> };

const query = (values: Record<string, string | number | undefined>) =>
  new URLSearchParams(Object.entries(values).filter(([, v]) => v !== undefined).map(([k, v]) => [k, String(v)])).toString();

const send = <T,>(method: string, path: string, body?: unknown) =>
  call<T>(path, { method, headers: headers(), body: body === undefined ? undefined : JSON.stringify(body) });

export const kb = {
  list: () => call<Doc[]>("/v1/documents"),
  get: (id: string) => call<DocDetail>(`/v1/documents/${id}`),
  chunks: (id: string) => call<{ count: number; chunks: Chunk[] }>(`/v1/documents/${id}/chunks`),
  upload: (file: File, fields: Record<string, string>) => {
    const form = new FormData();
    form.append("file", file);
    Object.entries(fields).forEach(([k, v]) => v && form.append(k, v));
    return call<Doc & { deduplicated: boolean }>("/v1/documents", { method: "POST", headers: headers(false), body: form });
  },
  replace: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return call<unknown>(`/v1/documents/${id}/versions`, { method: "POST", headers: headers(false), body: form });
  },
  update: (id: string, patch: Partial<Pick<Doc, "title" | "category" | "enabled" | "effective_from">> & { tags?: Record<string, string> }) => send<Doc>("PATCH", `/v1/documents/${id}`, patch),
  activate: (id: string, version: number) => send<unknown>("POST", `/v1/documents/${id}/versions/${version}/activate`),
  reindex: (id: string, asIs?: boolean) => send<unknown>("POST", `/v1/documents/${id}/reindex${asIs === undefined ? "" : `?as_is=${asIs}`}`),
  remove: (id: string, purge: boolean) => send<unknown>("DELETE", `/v1/documents/${id}${purge ? "?purge=true" : ""}`),
  search: (query: string) => post<{ reranked: SearchHit[]; timings: Record<string, number> }>("/v1/search", { query }),
  // many files: receive, check, decide, start, review (ADR 0004)
  status: () => call<KbStatus>("/v1/kb/status"),
  kinds: () => call<KbKind[]>("/v1/kb/kinds"),
  page: (f: { q?: string; kind?: string; state?: string; upload?: string; offset?: number; limit?: number }) =>
    call<{ total: number; documents: KbRow[]; kinds: { kind: string; n: number; enabled: number }[] }>(`/v1/kb/documents?${query(f)}`),
  bulk: (body: { action: "enable" | "disable" | "retry"; ids?: string[]; kind?: string; state?: string }) => post<{ changed: number }>("/v1/kb/documents/bulk", body),
  cleaning: (id: string) => call<KbCleaning>(`/v1/kb/documents/${id}/cleaning`),
  pause: (paused: boolean) => post<unknown>("/v1/kb/pause", { paused }),
  vectorsUrl: `${API}/v1/kb/vectors`,
  openUpload: (name: string) => post<{ id: string }>("/v1/kb/uploads", { name }),
  addFiles: (id: string, files: { file: File; path: string }[]) => {
    const form = new FormData();
    files.forEach((f) => form.append("files", f.file, f.file.name));
    form.append("paths", JSON.stringify(files.map((f) => f.path)));
    return call<{ received: number }>(`/v1/kb/uploads/${id}/files`, { method: "POST", headers: headers(false), body: form });
  },
  checkUpload: (id: string) => post<unknown>(`/v1/kb/uploads/${id}/check`, {}),
  getUpload: (id: string) => call<KbUpload>(`/v1/kb/uploads/${id}`),
  uploadFiles: (id: string, f: { status?: string; kind?: string; folder?: string; suggestion?: string; q?: string; offset?: number }) =>
    call<{ total: number; files: KbFile[] }>(`/v1/kb/uploads/${id}/files?${query(f)}`),
  preview: (fileId: string) => call<KbPreview>(`/v1/kb/files/${fileId}/preview`),
  decide: (id: string, body: { decision?: KbDecision | null; ids?: string[]; kind?: string; folder?: string; suggestion?: string; as_is?: boolean }) =>
    post<{ changed: number }>(`/v1/kb/uploads/${id}/decide`, body),
  startUpload: (id: string, reviewFirst: boolean) => post<unknown>(`/v1/kb/uploads/${id}/start`, { review_first: reviewFirst }),
  discardUpload: (id: string) => send<unknown>("DELETE", `/v1/kb/uploads/${id}`),
  review: (id: string) => call<KbReview>(`/v1/kb/uploads/${id}/review`),
  putLive: (id: string) => post<{ live: number }>(`/v1/kb/uploads/${id}/live`, {}),
  stats: () => call<{ documents: number; searchable_chunks: number; pending_jobs: number }>("/v1/stats"),
};

export const api = {
  trace: (id: string) => call<Trace>(`/v1/traces/${id}`),
  systemPrompt: () => call<{ sha: string; chars: number; text: string; departments: string[]; tools: string }>("/v1/agent/system-prompt"),
  feedback: (id: string, verdict: "correct" | "wrong") => post<unknown>(`/v1/traces/${id}/feedback`, { verdict, note: "" }),
  callers: () => call<Caller[]>("/v1/demo/callers"),
  voiceEngine: () => call<{ engine: "pipecat" | "builtin"; fallback: "builtin" | null }>("/v1/voice/engine"),
  newSession: async (caller_number: string | null, language: string, draft = false) => {
    const s = await post<{ id: string; session_token?: string; draft?: boolean }>("/v1/sessions", { caller_number, language, draft });
    if (s.session_token) sessionTokens.set(s.id, s.session_token); // sent back on every request of this session (X-Session-Token)
    return s;
  },
  ask: (question: string, session_id: string) => post<Reply>("/v1/ask", { question, session_id }),
  verify: (session_id: string, code: string) =>
    post<{ auth: Auth; message: string; reply: Reply | null }>("/v1/auth/verify", { session_id, code }),
  resend: (session_id: string) => post<{ auth: Auth; message: string }>("/v1/auth/resend", { session_id }),
  voiceTurn: (audio: Blob, session_id: string) => {
    const form = new FormData();
    form.append("file", audio, "question.webm");
    form.append("session_id", session_id);
    return call<VoiceTurn>("/v1/voice/turn", { method: "POST", headers: headers(false), body: form });
  },
};

// ── Call audit ──
export type Grounding = { level: "high" | "medium" | "low" | "none" | "n/a"; basis: string[]; score?: number };
export type CallSummary = {
  id: string; created_at: string; ended_at: string | null; end_reason: string | null; language: string | null;
  caller: string | null; verified_at: string | null; customer_id: string | null; turns: number; first_at: string | null;
  last_at: string | null; answered: number; unanswered: number; last_question: string | null; alerts: number;
  recordings: number; live: boolean;
  review_score: number | null; review_critical: boolean | null; review_needs_attention: boolean | null;
  review_mode: "judged" | "code_only" | null; review_labelled: boolean | null;
};
export type Turn = {
  id: string; created_at: string; question: string; answer: string; language: string; intent: string; outcome: string;
  total_ms: number; input: string; route: string | null; reason: string | null; why: string[];
  // every call to a bank system during this turn (ids masked to the last 4 digits)
  bank_calls?: { system: string; name: string; method: string; path: string; status: number | string; ms: number; attempts: number }[];
  understood: { question?: string; search?: string; personal?: Record<string, unknown> | null; facts?: Record<string, unknown> | null };
  sources: { chunk_id: string; document: string; section: string; score: number | null; snippet: string }[];
  citations: Citation[]; checks: { sentence: string; unsupported_numbers: string[] }[];
  bank: { fields: string[]; query: Record<string, unknown> } | null; grounding: Grounding | null;
  timings: Record<string, number>; stt_no_speech: number | null; prompt_version?: string; models?: Record<string, string>;
  feedback?: { verdict: string } | null; hash: string | null;
};
export type Recording = { id: string; trace_id: string | null; kind: "call" | "voice_note"; started_at: string; duration_ms: number;
  format: string; bytes: number; sha256: string; deleted_at: string | null; available: boolean };
export type CallEventRow = { created_at: string; kind: string; detail: Record<string, unknown> };
export type AuthEventRow = { created_at: string; event: string; detail: Record<string, unknown> };
export type AlertRow = { id: number; session_id: string | null; created_at: string; kind: string; severity: string; message: string };
export type CallRecord = {
  id: string; created_at: string; ended_at: string | null; end_reason: string | null; language: string | null; caller: string | null;
  customer_id: string | null; verified_at: string | null; chain_hash: string | null; chain_len: number;
  integrity: { status: "intact" | "broken" | "not_sealed"; turns_checked?: number; turn?: number; problem?: string; head?: string };
  turns: Turn[]; events: CallEventRow[]; auth_events: AuthEventRow[]; alerts: AlertRow[]; recordings: Recording[];
  review?: Review | null;
  metrics?: CallMetrics;
};

// ── Per-call speed and cost (brain services/call_metrics.py): computed from the stored turns when the record opens ──
export type Stats = { p50: number; p90: number; max: number; n: number } | null;
export type Tokens = { prompt_tokens: number; completion_tokens: number; cache_read_tokens: number };
export type TurnMetrics = {
  id: string; first_audio_ms: number | null; first_reply_ms: number | null; stages: Record<string, number>; slowest: string | null;
  tokens: Record<string, Tokens>; fallbacks: string[]; early_understanding?: boolean; tool_calls: number; tool_ms: number[]; spoken_chars: number;
};
export type CallMetrics = {
  turns: TurnMetrics[]; labels: Record<string, string>;
  summary: {
    replies: number; first_audio: Stats; first_audio_under_target_pct: number | null; target_ms: number; first_reply: Stats;
    answer_first_token: Stats; stages: Record<string, Stats>; time_share_pct: Record<string, number>;
    slowest_stage_counts: Record<string, number>; interruptions: number; interruption_rate_pct: number | null;
    tool_calls: number; tool_latency: Stats; fallbacks: number; early_understanding?: number; errors: number; tokens: Tokens;
    cost: { inr: number; parts: Record<string, number>; prices_not_set: string[] };
  };
};

// ── Post-call review: free code checks always, an LLM judge on a risk-weighted slice, a person's labels for calibration ──
export const DIMENSIONS = ["task_completion", "correctness", "conversation", "compliance", "handoff"] as const;
export type Dimension = (typeof DIMENSIONS)[number];
export type ReviewCheck = { name: string; ok: boolean; severity: "info" | "warn" | "fail"; detail: string };
export type Review = {
  session_id: string; mode: "judged" | "code_only"; reason: string; checks: ReviewCheck[]; model: string | null;
  score: number | null; critical: boolean; needs_review: boolean;
  judge: null | {
    dimension_scores: Record<Dimension, number>; evidence: { dimension: Dimension; dimensions?: Dimension[]; turn: number; quote: string }[];
    critical_failure: boolean; needs_human_review: boolean; failure_categories: string[]; recommended_fix: string;
    dropped_evidence?: number; findings?: Finding[];
  };
  human: null | { scores: Partial<Record<Dimension, number>>; critical: boolean; note: string };
};
// One problem the judge found: what happened, the quote (checked against the transcript), why it matters, the fix, where.
export type Finding = {
  category: string; source: "agent" | "system_failure" | "bank_system" | "knowledge_gap" | "unclear_caller" | "insufficient_evidence";
  turn: number; quote: string; quote_verified: boolean; what_happened: string; why_it_matters: string; fix: string; fix_area: string;
};
// The fix list: each problem the judge found is a to-do a person marks done (kept when its call is deleted).
export type FixItem = {
  id: number; created_at: string; session_id: string | null; turn: number | null; category: string; source: Finding["source"];
  fix_area: string; what_happened: string; why_it_matters: string; fix: string; quote: string;
  status: "open" | "done" | "wont_fix"; status_note: string; status_at: string | null;
};
export type ReviewSummary = {
  days: number; reviewed_calls: number; judged_calls: number; critical_calls: number; needs_review: number;
  average_score: number | null; average_by_dimension: Record<Dimension, number | null>;
  recurring_issues: { category: string; calls: number; agent_caused: number;
                      example: { session_id: string; what_happened: string; fix: string; fix_area: string } }[];
  issues_by_source: Record<string, number>; agent_issues_by_fix_area: Record<string, number>;
};
export type Calibration = {
  labelled_calls: number; exact_agreement: Record<Dimension, number | null>;
  agreement_within_one_point: Record<Dimension, number | null>;
  judge_minus_human: Record<Dimension, number | null>;  // above 0 = the judge is more generous than people
  critical_failure_recall: number | null; missed_critical_calls: string[]; false_positives: number; target: string;
};

export const audit = {
  calls: (q = "", before?: string, needsReview = false) =>
    call<CallSummary[]>(`/v1/calls?limit=50${q ? `&q=${encodeURIComponent(q)}` : ""}${before ? `&before=${encodeURIComponent(before)}` : ""}${needsReview ? "&needs_review=true" : ""}`,
                        { headers: headers(false) }),
  runReview: (id: string) => call<Review>(`/v1/calls/${id}/review`, { method: "POST", headers: headers(false) }),
  labelReview: (id: string, body: { scores: Partial<Record<Dimension, number>>; critical: boolean; note: string }) =>
    post<Review>(`/v1/calls/${id}/review/human`, body),
  calibration: () => call<Calibration>("/v1/reviews/calibration", { headers: headers(false) }),
  summary: (days = 30) => call<ReviewSummary>(`/v1/reviews/summary?days=${days}`, { headers: headers(false) }),
  fixes: (status: "open" | "done" | "wont_fix" | "all" = "open") => call<FixItem[]>(`/v1/fixes?status=${status}`, { headers: headers(false) }),
  setFix: (id: number, status: FixItem["status"], note = "") =>
    call<FixItem>(`/v1/fixes/${id}`, { method: "PATCH", headers: headers(true), body: JSON.stringify({ status, note }) }),
  call: (id: string) => call<CallRecord>(`/v1/calls/${id}`, { headers: headers(false) }),
  deleteCall: (id: string) => call<{ deleted: string }>(`/v1/calls/${id}`, { method: "DELETE", headers: headers(false) }),
  deleteRecording: (id: string, recordingId: string) =>
    call<{ deleted: string }>(`/v1/calls/${id}/recordings/${recordingId}`, { method: "DELETE", headers: headers(false) }),
  alerts: (after: number) => call<AlertRow[]>(`/v1/alerts?after=${after}`, { headers: headers(false) }),
  /** Recordings and the transcript are fetched and handed to the browser as a blob. */
  blob: async (path: string) => {
    const res = await fetch(API + path, { headers: headers(false) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `HTTP ${res.status}`);
    return res.blob();
  },
  recordingPath: (callId: string, recId: string) => `/v1/calls/${callId}/recordings/${recId}`,
  transcriptPath: (callId: string) => `/v1/calls/${callId}/transcript.txt`,
};

// ── Agent desk (people who take over from the AI) ──
export type HandoffNote = {
  headline?: string; ai_summary?: { text: string; mood: string; label: string; model: string } | null;
  summary: string; reason: string; department: string; language: string; verified: boolean; customer: string | null;
  segment: string | null; rm: string | null; caller: string | null; asked: string[]; done: string[]; alerts: string[];
  facts: Record<string, string>;
};
export type Handoff = {
  id: string; session_id: string; department: string; department_name: string; priority: number; reason: string;
  note: HandoffNote; status: "waiting" | "active" | "completed" | "abandoned" | "callback"; channel: "call" | "chat";
  created_at: string; accepted_at: string | null; ended_at: string | null; agent_name: string | null;
  disposition: string | null; agent_notes: string | null; wait_s: number; caller: string | null; live?: boolean;
};
export type DeskTurn = { at: string; caller: string; agent: string; outcome: string; language: string };
export type HandoffDetail = Handoff & { messages: HandoffMessage[]; transcript: DeskTurn[]; verification: { verified: boolean; verified_at: string | null } };
export type HandoffMessage = { id: number; sender: "customer" | "agent"; text: string; created_at: string };
export type CustomerHandoff = { status: string; department?: string; agent?: string | null; position?: number; messages?: HandoffMessage[] };

export const desk = {
  board: () => call<{ handoffs: Handoff[]; agents: string[]; departments: Record<string, string> }>("/v1/desk/handoffs", { headers: headers(false) }),
  get: (id: string) => call<HandoffDetail>(`/v1/desk/handoffs/${id}`, { headers: headers(false) }),
  accept: (id: string, agent_name: string) => post<Handoff>(`/v1/desk/handoffs/${id}/accept`, { agent_name }),
  message: (id: string, text: string) => post<HandoffMessage>(`/v1/desk/handoffs/${id}/messages`, { text }),
  complete: (id: string, disposition: string, notes: string) => post<Handoff>(`/v1/desk/handoffs/${id}/complete`, { disposition, notes }),
  // the customer's side of a chat that was handed over
  status: (sessionId: string, after = 0) => call<CustomerHandoff>(`/v1/handoffs/${sessionId}?after=${after}`),
  send: (sessionId: string, text: string) => post<HandoffMessage>(`/v1/handoffs/${sessionId}/messages`, { text }),
};

// Same-address API ("/"): build ws:// or wss:// from this page's own address.
export const wsUrl = (path: string) =>
  (BRAIN || window.location.origin).replace(/^http/, "ws") + "/api" + path;
export const traceUrl = (id: string) => `${API}/v1/traces/${id}`;

// ── Journeys: the catalogue of fixed sentences, prompts and settings (brain/content/), edited as a draft and released ──
export type Lang = string; // "en" (the source), "hi", "hinglish", or a language a release added
export type Texts = Record<Lang, string>;
export type TextChanges = Record<Lang, string | null>; // null: remove a translation (added languages only)
export type Language = { code: string; name: string; style: string; script?: string; spoken?: boolean; source?: boolean;
  added?: boolean; changed?: boolean; missing?: number };
export type Step = { name: string; messages: string[] };
export type Journey = { id: string; name: string; steps: Step[] };
export type Domain = { id: string; name: string; journeys: Journey[] };
export type Message = {
  text: Texts; note: string; placeholders: string[];
  name: string; named: boolean; rule: string; created: boolean; // readable name, when it is said, made on this page
  locked?: string; // why it can't be edited here (a grammar word list, an internal question)
  live?: Texts; // the live wording, when the draft differs
  auto?: Lang[]; // languages the AI wrote
};
export type Prompt = { text: string | Record<string, string>; about: string; locked: boolean; live?: string | Record<string, string> };
export type Department = { priority: number; always_open: boolean; handles: string };
export type Issue = { department: string; ticket: string; category: string; search: string };
export type Settings = { departments: Record<string, Department>; tat_days: Record<string, number>; issues: Record<string, Issue> };
export type Problem = { level: "error" | "warning"; area: string; id: string; text: string; step?: string };
export type Change = { area: string; steps?: { added: string[]; removed: string[]; changed: string[] }; mode?: string[]; id: string; before?: unknown; after?: unknown; translation_only?: boolean };
export type RolloutState = { stable: number; canary: number | null; share: number; since: string | null; changed_at: string; changed_by: string };
export type Editor = {
  draft: { id: number; rev: number; author: string; updated_at: string; evidence_stale?: boolean;
    evidence?: { rev: number; at: string; total: number; passed: number; failed: number; critical_failed: string[] } | null };
  changes: Change[]; problems: Problem[]; needs_translation: string[];
  tree: Domain[]; messages: Record<string, Message>; aliases: Record<string, string>;
  prompts: Record<string, Prompt>; settings: Settings; live_settings: Settings; team_names: Record<string, string>;
  rollout: RolloutState; canary_shares: number[]; languages: Language[]; max_translate: number;
  flows: Record<string, Flow>; phrases: Record<string, Phrase>; intents: Record<string, Intent>;
  tests: Record<string, SavedTest>; patterns: Record<string, Pattern>; capabilities: CapabilityCatalogue;
  hooks: Record<string, string>; modes: string[]; usage: Record<string, Usage[]>;
  phrase_usage: Record<string, { journey: string; step: string; label: string }[]>;
  live_flows: Record<string, { mode: string; status: string }>; demo_callers: string[];
};
export type DraftChanges = {
  flows?: Record<string, Flow | null>; phrases?: Record<string, Phrase | null>; intents?: Record<string, Intent | null>;
  tests?: Record<string, SavedTest | null>; responses?: Record<string, { name: string; about?: string; archived?: boolean } | null>;
  meta?: Record<string, { name: string } | null>;
  messages?: Record<string, TextChanges | null>; prompts?: Record<string, string | Record<string, string> | null>;
  settings?: Record<string, Record<string, unknown>>; tree?: Domain[] | null;
  languages?: Record<string, { name?: string; style: string } | null>;
};
export type ArmStats = { turns: number; calls: number; p50_ms: number | null; done: number; failed: number; handoff: number;
  judged: number; score: number | null };
export type ReleaseInfo = { id: number; notes: string; author: string; published_at: string; changes: number };
export type RolloutEvent = { id: number; at: string; action: string; stable_id: number | null; canary_id: number | null;
  canary_pct: number; who: string; notes: string };
export type Releases = { releases: ReleaseInfo[]; log: RolloutEvent[]; rollout: RolloutState;
  stats: { since: string; share: number; stable: ArmStats; canary: ArmStats } | null };
export type TestCase = { id: string; group: string; caller: string | null;
  turns: { say: string; outcome?: string[]; has?: string[]; has_any?: string[]; lacks?: string[]; max_words?: number }[] };
export type Reference = { guardrails: { name: string; what: string; where: string }[];
  tests: { smoke: TestCase[]; regression: TestCase[]; golden_count: number } };

export const journeys = {
  get: () => call<Editor>("/v1/content", { headers: headers(false) }),
  save: (rev: number, author: string, changes: DraftChanges) => send<Editor>("PATCH", "/v1/content/draft", { rev, author, changes }),
  /** No ids: every changed sentence still missing a language. Ids: translate those now, into `languages` (default all). */
  translate: (author: string, opts: { ids?: string[]; languages?: string[]; hint?: string; fill_missing?: boolean } = {}) =>
    post<{ translated: number; failed: { id: string; text: string }[]; remaining: number; editor: Editor }>("/v1/content/draft/translate", { author, ...opts }),
  discard: () => send<Editor>("DELETE", "/v1/content/draft?confirm=true"),
  publish: (share: number, notes: string, author: string) => post<Editor>("/v1/content/publish", { share, notes, author }),
  rollout: (action: "promote" | "share" | "stop" | "live", author: string, extra: { share?: number; release?: number } = {}) =>
    post<Releases>("/v1/content/rollout", { action, author, ...extra }),
  releases: () => call<Releases>("/v1/content/releases", { headers: headers(false) }),
  reference: () => call<Reference>("/v1/content/reference", { headers: headers(false) }),
};

// ── The journey platform (ADR 0011): executable journeys, capabilities, intents, tests, copilot, requests ──
export type Cond = { field: string; op: string; value?: string | number | boolean | string[] };
export type Choice = { id: string; label: string; words: Record<string, string[]> };
export type FlowStep = {
  id: string; type: "say" | "ask" | "use" | "branch" | "each" | "handover" | "goto" | "end" | "legacy"; label: string;
  next?: string | null; response?: string; field?: string; values?: Record<string, string>; override?: Record<string, string> | null;
  expect?: "yes_no" | "choice"; choices?: Choice[]; on?: Record<string, string>; confirms?: string; save_as?: string;
  reprompt?: string; retries?: number; capability?: string; args?: Record<string, string>;
  rules?: { label: string; when: Cond[]; next: string | null }[]; else?: string | null;
  list?: string; as?: string; do?: string; department?: string; ask_first?: boolean; reason?: string; journey?: string;
  outcome?: string; discloses?: string[]; capitalize?: boolean;
};
export type ReadableStep = { id: string; type: string; label: string; next?: unknown; says?: string; capability?: string;
  rules?: { label: string; when: string; next: string | null }[] };
export type Flow = {
  id: string; name: string; description: string; status: "enabled" | "disabled" | "archived"; mode: "legacy" | "live";
  hook: string; entry: { label?: string; when: Cond[] }[]; start: string; steps: Record<string, FlowStep>; order: string[];
  problems?: Problem[]; rules?: ReadableStep[]; uses?: { responses: string[]; phrases: string[]; capabilities: string[] };
  needs_verification?: boolean; changed?: boolean; is_new?: boolean;
};
export type Phrase = { id: string; name: string; about?: string; subject?: string; code_rule?: string;
  variants: { label: string; when: Cond[]; response: string; values: Record<string, string> }[];
  default: { label?: string; response: string; values: Record<string, string> } };
export type Intent = { id: string; name: string; description: string; journey: string; status: string; recognition: "code" | "custom";
  match?: Record<string, unknown>; examples: Record<string, string[]> };
export type TurnExpect = { outcome?: string; responses?: string[]; says?: string[]; not_says?: string[]; disclosed?: string[];
  capabilities?: string[]; not_capabilities?: string[]; handover?: string; path?: string[] };
export type SavedTest = { id: string; name: string; journey: string; critical: boolean; caller: string; language: string;
  turns: { request?: Record<string, unknown>; reply?: string; expect: TurnExpect }[] };
export type Pattern = { id: string; name: string; what: string; where: string; responses: string[]; settings: Record<string, string>;
  override: string };
export type FieldSpec = { name: string; kind: string; label: string; about: string; operators: string[]; values?: string[];
  fields?: FieldSpec[] };
export type Capability = { id: string; name: string; about: string; kind: "read" | "action"; needs_verification: boolean;
  consent: boolean; inputs: FieldSpec[]; outputs: FieldSpec[]; statuses: Record<string, string>; discloses: string };
export type CapabilityCatalogue = { capabilities: Capability[]; request: FieldSpec[]; caller: FieldSpec[];
  operators: Record<string, string[]> };
export type Usage = { kind: "flow" | "phrase" | "code"; journey?: string; journey_name?: string; step?: string; label?: string;
  local_variation?: boolean; phrase?: string; name?: string; where?: string };
export type TraceStep = { step: string; type: string; label: string; rule?: string; next?: string | null; response?: string;
  said?: string; capability?: string; status?: string; outputs?: Record<string, unknown>; reply?: string; items?: number;
  waits_for?: string; local_variation?: boolean };
export type SimTurn = { said: string[]; outcome: string; trace: TraceStep[]; run: Record<string, unknown> | null;
  handover: { department: string; ask_first: boolean } | null; disclosed: string[]; capabilities: string[]; responses: string[];
  handed_back: boolean; request: Record<string, unknown>; expect: TurnExpect; error?: string };
export type TestResult = { id: string; name: string; journey: string; critical: boolean; passed: boolean; problems: string[];
  turns: { said?: string[]; outcome?: string; problems: string[]; trace?: TraceStep[] }[] };
export type Coverage = { tests: number; steps: [number, number]; rules: [number, number]; responses: [number, number];
  untested_steps: string[]; untested_rules: string[]; untested_responses: string[] };
export type TestRun = { total: number; passed: number; failed: number; critical_failed: string[]; results: TestResult[];
  coverage: Record<string, Coverage>; rev: number };
export type ReviewFinding = { kind: string; severity: "high" | "medium" | "low"; step: string; text: string; suggestion_type: string;
  suggestion: string; test?: SavedTest };
export type DraftProposal = { journey: string; domain: string; questions: string[]; changes: DraftChanges; problems: Problem[] };
export type CapabilityRequest = { id: number; created_at: string; journey: string; step: string; need: string; sample: string;
  expected: string; missing: string; status: string; note: string; author: string };

export const platform = {
  runTests: (journey?: string) => post<TestRun>("/v1/content/tests/run", { journey: journey ?? null }),
  simulate: (body: { journey: string; caller: string; language: string; request?: Record<string, unknown> | null; reply?: string;
    run?: Record<string, unknown> | null }) => post<SimTurn>("/v1/content/simulate", body),
  checkRouting: (intents: string[] | null, limit: number) => post<{ checked: number; right: number;
    results: { intent: string; language: string; example: string; got: string; ok: boolean; error?: string }[] }>(
    "/v1/content/intents/check", { intents, limit }),
  review: (journey: string) => post<{ summary: string; findings: ReviewFinding[] }>("/v1/content/copilot/review", { journey }),
  draft: (brief: string, domain: string) => post<DraftProposal>("/v1/content/copilot/draft", { brief, domain }),
  requests: (journey?: string) => call<CapabilityRequest[]>(`/v1/content/requests${journey ? `?journey=${encodeURIComponent(journey)}` : ""}`,
    { headers: headers(false) }),
  addRequest: (body: { journey: string; step?: string; need: string; sample?: string; expected?: string; missing?: string; author: string }) =>
    post<CapabilityRequest>("/v1/content/requests", body),
  updateRequest: (id: number, status: string, note: string, author: string) =>
    send<CapabilityRequest>("PATCH", `/v1/content/requests/${id}`, { status, note, author }),
};

// ── Voice engine comparison (voicetest/run.py results, served read-only by the brain) ──
export type VtRate = { ok: number; n: number; rate: number | null };
export type VtValue = number | string | VtRate | null;
export type VtVariant = { key: string; label: string; engine?: string | null; modes?: Record<string, string> | null;
  metrics: Record<string, VtValue>; wrong_intents: { clip: string; expected: string; got: string; heard_as: string[] }[] };
export type VtRowDef = { key: string; label: string; unit: string; better?: "low" | "high" };
export type VtCut = { clip?: string; words?: string; should_stop?: boolean; after_s?: number; interrupted_event?: boolean;
  audio_stop_ms?: number | null; agent_was_talking?: boolean; skipped?: string; expect?: string; new_voice_to_voice_ms?: number | null };
export type VtStep = { step: number; kind: "say" | "code"; clip?: string; words?: string; lang?: string; expect?: string;
  at_s?: number; heard_as?: string[]; user_turns?: number; talk_over?: boolean; voice_to_voice_ms?: number;
  to_words_ms?: number; words_to_first_sentence_ms?: number; first_sentence_to_audio_ms?: number; intent?: string;
  auth?: string; code_to_voice_ms?: number; error?: string; cut?: VtCut;
  reply_gaps?: { gaps_400ms: number; longest_gap_ms: number; talk_s: number } };
export type VtCallRun = { variant: string; rep: number; wav?: string; seconds?: number; error?: string | null; steps: VtStep[] };
export type VtCall = { id: string; what: string; lang: string; noise: [string, number] | null; runs: VtCallRun[] };
export type VtVerdict = { winner: string | null; failed_guards: Record<string, string[]>; turns_measured: number; rule: string;
  against_builtin: Record<string, { p50_gain_ms: number; p90_change_ms: number; worth_switching: boolean; rules: Record<string, boolean> }> };
export type VtRun = { tag: string; meta: { started?: string; finished?: string; note?: string; repeat?: number; calls?: string[];
    engines?: Record<string, Record<string, unknown>> };
  variants: VtVariant[]; rows: { title: string; rows: VtRowDef[] }[]; verdict: VtVerdict; calls: VtCall[] };
export type VtRunRow = { tag: string; started?: string; finished?: string; note: string; calls: number; repeat?: number;
  variants: { key: string; label: string }[]; winner?: string | null; turns?: number };

export const voicetest = {
  runs: () => call<VtRunRow[]>("/v1/voicetest/runs", { headers: headers(false) }),
  run: (tag: string) => call<VtRun>(`/v1/voicetest/runs/${encodeURIComponent(tag)}`, { headers: headers(false) }),
  /** A call's stereo recording (left caller, right agent), fetched with the key header and played from a blob. */
  audio: async (tag: string, wav: string) => {
    const res = await fetch(`${API}/v1/voicetest/runs/${encodeURIComponent(tag)}/audio/${encodeURIComponent(wav)}`,
      { headers: headers(false) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `HTTP ${res.status}`);
    return res.blob();
  },
};

// ── Testing page (ADR 0012): suites, runs, results, history, drafts (brain /v1/testing) ──
export type TsOption = { key: string; type: "choice" | "text" | "int" | "bool"; label: string; choices?: string[];
  default?: string | number | boolean; min?: number; max?: number };
export type TsSuite = { id: string; title: string; group: string; cost: "free" | "replay" | "live"; what: string; path?: string;
  options?: TsOption[] };
export type TsInfo = { runner: "off" | "local" | "queue"; suites: TsSuite[]; tests_found: boolean };
export type TsStatus = "queued" | "running" | "passed" | "failed" | "error" | "cancelled" | "skipped";
export type TsGate = { name: string; value: unknown; target: string; ok: boolean; note?: string };
export type TsRun = { id: string; suite: string; title: string; status: TsStatus; params?: Record<string, unknown>; trigger?: string;
  created?: string; started?: string; finished?: string | null; host?: string; error?: string; paid?: boolean;
  progress?: { done: number; total: number | null; current: string };
  summary?: { passed?: number; failed?: number; skipped?: number; error?: number; total?: number; seconds?: number };
  gates?: TsGate[]; metrics?: Record<string, unknown>; cost?: Record<string, unknown>;
  links?: { voicetest_tag?: string }; git?: { commit?: string; dirty?: boolean }; legacy?: boolean };
export type TsItem = { id: string; name: string; group: string; status: "passed" | "failed" | "skipped" | "error";
  duration_ms: number | null; message: string; details?: Record<string, unknown> };
export type TsRunFull = TsRun & { items: TsItem[] };
export type TsTest = { id: string; name: string; group: string; file?: string; doc?: string; file_doc?: string; tags?: string[];
  cases?: number; caller?: string | null; turns?: Record<string, unknown>[] };
/** One file of a suite (a pytest file, a pack, calls.py) and what it is for (its docstring). */
export type TsFile = { file: string; doc: string; count: number };
/** Read by the brain from the test files themselves (nothing run), so it follows every added or removed test.
 *  source: "files", or "last run <id>" for tests only known by running code, or "none". */
export type TsCatalogue = { built: string | null; suites: Record<string, { count: number; tests: TsTest[]; files: TsFile[]; source: string }> };
export type TsHistory = { run: string; status: string; duration_ms: number | null; created?: string; commit?: string; message: string }[];
export type TsDraftTurn = { say: string; outcome: string[]; has?: string[]; has_any?: string[]; lacks?: string[];
  max_words?: number; first_kind?: string };
export type TsDraft = { id: string; cls?: string; caller: string | null; tags?: string[]; turns: TsDraftTurn[]; note?: string; added?: string };

export const testing = {
  info: () => call<TsInfo>("/v1/testing", { headers: headers(false) }),
  catalogue: () => call<TsCatalogue>("/v1/testing/catalogue", { headers: headers(false) }),
  runs: (suite?: string) => call<TsRun[]>(`/v1/testing/runs${suite ? `?suite=${encodeURIComponent(suite)}` : ""}`, { headers: headers(false) }),
  run: (id: string) => call<TsRunFull>(`/v1/testing/runs/${encodeURIComponent(id)}`, { headers: headers(false) }),
  log: async (id: string) => {
    const res = await fetch(`${API}/v1/testing/runs/${encodeURIComponent(id)}/log`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.text();
  },
  start: (suite: string, params: Record<string, unknown>, confirm_cost = false) =>
    post<TsRun>("/v1/testing/runs", { suite, params, confirm_cost }),
  cancel: (id: string) => post<TsRun>(`/v1/testing/runs/${encodeURIComponent(id)}/cancel`, {}),
  history: (suite: string, item: string) =>
    call<TsHistory>(`/v1/testing/history?suite=${encodeURIComponent(suite)}&item=${encodeURIComponent(item)}`, { headers: headers(false) }),
  drafts: () => call<TsDraft[]>("/v1/testing/drafts", { headers: headers(false) }),
  saveDraft: (d: TsDraft) => post<TsDraft>("/v1/testing/drafts", d),
  deleteDraft: (id: string) => send<{ deleted: string }>("DELETE", `/v1/testing/drafts/${encodeURIComponent(id)}`),
};
