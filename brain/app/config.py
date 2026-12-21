"""Settings, read from environment variables and `.env`. Every tunable and every provider choice lives here."""

from datetime import date
from functools import lru_cache
from pathlib import Path

from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # ── LLM ── provider: "openai" = any OpenAI-compatible API (Groq, OpenAI, vLLM...) | "bedrock" = AWS Bedrock
    llm_provider: str = "openai"
    groq_api_key: SecretStr = SecretStr("")  # key for the OpenAI-compatible endpoint; never printed
    llm_base_url: str = "https://api.groq.com/openai/v1"
    understand_model: str = "openai/gpt-oss-20b"  # Bedrock: an India geo profile ID (in.…); never apac./global (ADR 0026)
    answer_model: str = "openai/gpt-oss-120b"
    llm_timeout_s: float = 20.0
    llm_idle_reset_s: float = 50.0  # Bedrock: after this long idle, open a fresh connection (a dropped one hangs 20 s); 0 = never
    # Bedrock: no first word after this long = the same request is sent once more and the first to start writing is kept
    # (adapters/bedrock.py, "Hedged requests"). The slow part is Bedrock's queue, not our network (office, 18 Dec). 0 = off
    llm_hedge_after_ms: int = 1800
    llm_retry_budget_s: float = 4.0  # max total wait for retries (429/5xx) per call; then fail fast with a clear reply
    judge_model: str = "openai/gpt-oss-20b"  # post-call judge and eval judge: a different model from the agent's (120b), so its quota is separate. llama-3.3-70b is no longer offered (404, 6 Nov 2026)
    llm_replay_dir: Path | None = None  # evals only: cache every real LLM response on disk, keyed by the exact request
    llm_fallback: str = ""  # JSON map {"primary model": "fallback model"}; only models that passed the smoke set (PHASE-4-PLAN §7.3)
    aws_region: str = "ap-south-1"  # Bedrock and S3; credentials come from the standard AWS chain
    aws_bearer_token_bedrock: SecretStr = SecretStr("")  # Bedrock API key (laptop / POC); empty = the AWS chain (IAM role on AWS). Never printed
    # Bedrock streamed replies: "responses" (the Responses API with a cache breakpoint after the system message; falls
    # back to Converse by itself if refused) | "converse" (ConverseStream). Office route test, 22 Dec, 14 turns each: both
    # 13/14, first token median 944 vs 988 ms, whole reply 1,034 vs 1,022 ms: a tie. In a real call only Responses
    # reuses the ~3,300 fixed tokens across turns (A2: 3,301 cached from turn 3; Converse 0), at a tenth of the price
    bedrock_stream_api: str = "responses"
    bedrock_cache_mode: str = "implicit"  # implicit = also reuse a turn's first call in its second | explicit = system only
    # How long the model thinks before it answers, per step: none | low | medium | high (GPT-5.6 Luna on Bedrock also
    # xhigh, max; its own default is medium; Groq's gpt-oss takes low / medium / high, "none" is sent as low). "low" is
    # what every eval so far ran with. "" = send nothing (the model's default). Compare levels on /calls (each call's Speed & cost tab).
    understand_reasoning_effort: str = "low"  # routing JSON: kinds, risk flags, several requests in one messy sentence
    answer_reasoning_effort: str = "low"  # the spoken KB answer (figure-checked); "none" is the first thing to try for speed
    # The model's short account of its own reasoning, kept on each answer's record (/calls, the console's details) and
    # in the log: "" = off (default) | auto | concise | detailed. OpenAI models never return the raw reasoning, only
    # this summary. Costs output tokens and may delay the first word: for test runs, not live traffic. Bedrock only.
    llm_reasoning_summary: str = ""

    # ── Vaani: the one-call agent (brain/app/agent/, ADR 0040) ──
    # AGENT_ENGINE=vaani: new requests in its departments (products, accounts, general) go to the one-call agent; any
    # other department, a fraud or "a person please" sentence, or a question v1 is waiting on stays with v1.
    # v1 = the agent is off (the kill switch for the new engine: set v1 and restart).
    agent_engine: str = "v1"
    agent_model: str = ""  # empty = ANSWER_MODEL
    agent_reasoning_effort: str = "low"
    # How long the call waits for the early search before it starts without passages (it can still ask for a search).
    agent_search_wait_ms: int = 350
    agent_capability_timeout_s: float = 4.0  # a capability slower than this: an honest "could not get that" (D12)
    # What each turn records and logs (the console's details, /calls, the brain's console):
    agent_trace_prompts: bool = True  # the messages sent and the model's raw output on each answer's record
    agent_log_turns: str = "summary"  # console: off | summary (one block per turn) | full (also the messages sent)
    # AGENT_TOOLS: the one switch for everything the agent can DO. on (default) | off = answers from the knowledge base
    # only: no bank data, no keypad check, no card actions, tickets or journeys, in either engine. A request that needs
    # one hears "I can't do that for you on this call" and is offered a colleague of the right team. AGENT_DISABLED
    # (below) switches single capabilities or departments off; AGENT_ENGINE=v1 switches the whole Vaani engine off.
    agent_tools: str = "on"
    agent_disabled: str = ""  # capabilities switched off, comma-separated (e.g. "transactions"): they can only restrict

    # ── Local models ──
    embed_model: str = "BAAI/bge-m3"
    embed_dim: int = 1024
    rerank_model: str = "BAAI/bge-reranker-v2-m3"
    device: str = "auto"  # auto = GPU (fp16) when available, else CPU; or force "cpu" / "cuda"
    # CPU threads for the search models (torch or onnx). Never 0 (= every core) when other models share the process:
    # PyTorch splits each embedding across its threads and waits for the slowest, so one thread losing its core to the
    # PII model, Silero or Smart Turn stalls the whole query (measured 13 Dec: 8 threads 0.3-4 s, 4 threads 0.19-0.26 s).
    search_threads: int = 4
    search_runtime: str = "torch"  # local search models: torch (PyTorch; GPU or CPU) | onnx (ONNX Runtime, CPU only; ADR 0029)
    # Where the two models run: "local" = inside this process (default) | "http" = our search server
    # (`python -m app search`, on a GPU machine) | "sagemaker" = the same server image as a SageMaker endpoint
    # (deploy/README.md). Same model code in all three, so the same scores and no re-indexing when switching.
    search_provider: str = "local"
    search_url: str = ""  # http mode: e.g. http://au-search.internal:8200
    search_token: SecretStr = SecretStr("")  # shared by brain and search server; never printed
    sagemaker_endpoint: str = ""  # sagemaker mode: the endpoint's name (in AWS_REGION); the caller needs sagemaker:InvokeEndpoint
    # Keep the search model warm while idle: one tiny embedding when it has not run for this many seconds (0 = off).
    # Without it, the first question after a few idle minutes took 3-4.5 s to embed on the office laptop (Docker, CPU).
    embed_keep_warm_s: int = 60
    search_timeout_s: float = 3.0  # per question-time request (embed one query / rerank one list)
    search_ingest_timeout_s: float = 60.0  # per batch of chunks while a document is indexed

    # ── Storage ──
    data_dir: Path = ROOT / "data"
    database_url: str = ""  # empty = private Postgres (pgserver) under data_dir/pg

    # ── Tests (ADR 0039): the repository's tests/ folder, the answer packs, and running tests from the Testing page ──
    # tests_dir: the suite list (suites.yaml) and the tests themselves; absent in the UAT image (the page then only
    # shows past runs). test_packs_dir: the conversation packs /journeys lists (the image copies them to /app/testpacks).
    tests_dir: Path = ROOT.parent / "tests"
    test_packs_dir: Path = Field(default_factory=lambda: ROOT.parent / "tests" / "conversation" / "packs"
                                 if (ROOT.parent / "tests" / "conversation" / "packs").is_dir() else ROOT / "testpacks")
    # Who runs a test the page asks for: off (default; never on in UAT or production) | local (the brain starts
    # `python -m tests run` itself: the laptop, brain run with python app.py) | queue (the test-runner service picks it
    # up: Docker Compose, `docker compose --profile test up -d tester`)
    test_runner: Literal["off", "local", "queue"] = "off"
    # Vector search: "pgvector" (default; HNSW index inside Postgres: Docker locally, RDS on AWS) | "numpy" (exact
    # search in memory, no extra library; the fallback for a Postgres without pgvector). Postgres keeps every vector.
    vector_store: str = "pgvector"
    # Trust the operating system's certificate store for HTTPS (truststore) instead of Python's own list (certifi).
    # Needed behind an office proxy that inspects HTTPS with the company's root certificate (Sarvam, Bedrock, Groq
    # then fail with CERTIFICATE_VERIFY_FAILED). Off by default, so AWS behaves as before.
    use_system_certs: bool = False
    file_store: str = "local"  # local | s3 (AWS S3 or any S3-compatible store such as MinIO)
    s3_bucket: str = ""
    s3_prefix: str = "brain/"
    s3_endpoint_url: str = ""  # e.g. http://127.0.0.1:9000 for MinIO; empty = AWS

    # ── Retrieval and answering ──
    dense_query: str = "english"  # embed the English rewrite ("english") or the caller's own words ("original")
    dense_k: int = 30
    keyword_k: int = 30
    # The cross-encoder reranker after RRF. "auto" (default) = on only where it is fast: a GPU in this process, or the
    # GPU search server / SageMaker (SEARCH_PROVIDER=http|sagemaker). On a CPU (the company laptop, EKS for UAT) it is
    # off: reranking 16 passages there takes 13-37 s. Off = the passages keep the RRF order, the model isn't loaded, and
    # the refusal gate uses MIN_DENSE_SCORE (ADR 0031). true / false force it. After start-up this is always a bool.
    rerank: bool | str = "auto"
    rerank_candidates: int = 16
    rerank_max_tokens: int = 384
    context_chunks: int = 5
    # Reranker off: the RRF order is less precise, so one more passage goes to the answer model. Measured 25 Nov on
    # the 52 English golden questions with known sources: the right passage is in RRF's top 5 for 92.3%, top 6 96.2%,
    # top 8 still 96.2%. The answer model picks what it uses and cites it (ADR 0031).
    context_chunks_rrf: int = 6
    min_rerank_score: float = 0.03  # below this, the top chunk is not trusted (refuse)
    # Reranker off only: the refusal gate. The best embedding similarity (bge-m3 cosine) between the search query and the
    # passages; below this the KB has nothing on the question (refuse). Checked 25 Nov on all 105 golden questions: every
    # answerable one scored 0.48-0.78, so 0.35 never refuses a good question. Answerable and unanswerable questions overlap
    # (unanswerable 0.48-0.67), so no threshold can separate them: a related but unanswerable one ("HDFC's FD rate")
    # reaches the answer model, which says NO_ANSWER, and the figure check stops invented numbers. Watch /calls
    # ("closest passage by meaning") on real Hindi / Hinglish calls before raising it.
    min_dense_score: float = 0.35
    # Pipecat calls: understand the words while the engine waits to be sure the caller has finished; used only when the
    # turn's understanding input turns out identical (conversation.prepare). Costs one unused LLM call when they go on.
    early_understanding: bool = True
    # off | llm. llm = the understanding call also says whether the caller finished their sentence
    # (prompts/turn_completion.md), in place of the "...and / aur" word rule: unfinished -> the engine keeps listening
    # (up to INCOMPLETE_WAIT_MS); finished while Smart Turn still waits -> the reply starts at once.
    # One env name, two readers: this brain-wide value (off: text turns and the built-in engine) and Pipecat's own
    # (pipecat_agent/config.py, default llm), which asks for it per call. Unset = Pipecat calls use it, nothing else
    # does; TURN_COMPLETION=off turns it off for Pipecat calls too. Both are logged at startup.
    turn_completion: str = "off"
    history_turns: int = 6  # recent turns the understanding step sees; caller facts (senior citizen...) last the whole call

    # ── Ingestion ──
    max_upload_mb: int = 100
    chunk_target_words: int = 180
    chunk_max_words: int = 260
    product_title_prefixes: str = "AU "  # bold headings starting with this are product-level titles ('|'-separated)

    # ── Voice (only loaded when voice_enabled) ──
    voice_enabled: bool = True
    # Which engine carries the Test console's live call: pipecat (the Pipecat service, pipecat/, ADR 0034; phone calls
    # always use it) | builtin (this process, app/voice/). With pipecat, the console falls back to builtin when the
    # Pipecat service can't be reached, so setting builtin is the way back to our own engine.
    voice_engine: Literal["pipecat", "builtin"] = "pipecat"
    # Serve the Pipecat engine in this process (ADR 0038). false: it runs as its own container in the same pod
    # (`python -m pipecat_agent`, deploy/eks-pipecat-sidecar/), or not at all
    pipecat_in_brain: bool = True
    # sarvam_realtime / sarvam_ws: one WebSocket each per call, streamed (the same Sarvam APIs as the Pipecat engine)
    stt_provider: str = "groq"  # groq (Whisper API) | sarvam (REST per utterance) | sarvam_realtime (WebSocket, streaming)
    tts_provider: str = "edge"  # edge (free, dev only) | sarvam (HTTP streaming) | sarvam_ws (WebSocket)
    sarvam_stt_stream: str = "fast"  # sarvam_realtime: Sarvam's flush profile, fast | balanced (the Pipecat engine reads it too)
    stt_model: str = "whisper-large-v3-turbo"  # Groq Whisper model (STT_PROVIDER=groq, and the Sarvam fallback)
    stt_vocabulary: str = "extended"  # base (product names) | extended (+ banking terms) | none; "extended" won the A/B test of 6 Nov (Whisper; the A/B tool was removed 17 Nov)
    sarvam_api_key: SecretStr = SecretStr("")
    sarvam_stt_model: str = "saaras:v4"  # saaras:v4 (latest; same price; takes key terms from STT_VOCABULARY) | saaras:v3
    sarvam_stt_mode: str = "codemix"  # transcribe | codemix (Hinglish keeps English words in Latin script) | translit | verbatim
    # bulbul:v4-flash: Rs 2 / 1,000 chars, 60 requests a minute on the basic plan | bulbul:v3: Rs 3, capped at 30 a minute
    sarvam_tts_model: str = "bulbul:v4-flash"
    # bulbul:v4-flash voices are personas per language; the same woman (Ishita) in all three of our reply languages
    sarvam_v4_speakers: str = "en:ishita_en_customer,hi:ishita_hi_banking,hinglish:ishita_enhi_customer"
    sarvam_speaker: str = "priya"  # bulbul:v3 / v2 voice for every language (v3 female: priya, neha, ritu, pooja, kavya, shruti)
    sarvam_pace: float = 1.0  # 0.5-2.0. Tune by ear: v4-flash at 1.0 already speaks ~6-7% faster than v3 at 1.0
    speech_fallback: bool = True  # if Sarvam fails, that request uses Groq Whisper / Edge; out of credits or bad key -> backup until restart
    # Edge voices per reply language. Neerja: Indian English and the fastest Edge voice (~1 s to first audio);
    # the "Expressive" and "Multilingual" voices sound a little more natural but take 3-5 s. Production: Sarvam.
    tts_voice_en: str = "en-IN-NeerjaNeural"
    tts_voice_hi: str = "hi-IN-SwaraNeural"
    tts_voice_hinglish: str = "en-IN-NeerjaNeural"
    tts_speed_pct: int = 10  # Edge voices only: speak this much faster than normal (Sarvam's speed is sarvam_pace)
    audio_rate: int = 16000  # PCM16 mono in and out of the voice API
    vad_start_ms: int = 200  # speech must last this long to count as speech (ignores clicks/noise bursts)
    end_silence_ms: int = 700  # silence that ends a turn when the transcript looks complete
    max_end_silence_ms: int = 1500  # cap of the adaptive wait for complete-sounding turns (callers who pause a lot)
    # Wait this long when the words sound unfinished ("aur...", "and...", "पूछनी थी कि"). 1500 cut a Hindi caller off
    # (17 Nov); LiveKit's turn detector waits up to 2.5 s on an unfinished turn, Pipecat's Smart Turn 3 s.
    incomplete_wait_ms: int = 2500
    max_utterance_s: float = 30.0
    bargein_min_ms: int = 350  # caller speech while the agent talks must last this long to lower the agent's volume
    no_input_s: float = 8.0  # re-prompt after this much silence; end the call after the second time
    code_wait_s: float = 30.0  # while a keypad code is awaited (finding the SMS takes time): remind after this, end after twice
    playback_lead_ms: int = 200  # how far ahead of real time agent audio is sent (smaller = faster barge-in)
    max_live_calls: int = 9  # live voice calls this process takes at once; the next is refused as "busy" (WebSocket close 1013). 0 = no limit. 9 = the cost sheet's calls per container (one process = one core; PROJECT-GUIDE §26.11)

    # ── Call audit: recordings ──
    record_calls: bool = True  # live calls (stereo) and voice notes are recorded, encrypted: data_dir/recordings, or S3 with file_store=s3
    recording_key: SecretStr = SecretStr("")  # base64 of 32 bytes (AES-256); empty = a local key file (dev only)
    judge_mode: str = "all"  # post-call review: all (every call, development) | selective (risk-weighted + 10% sample) | off
    recording_retention_days: int = 0  # delete recordings older than this; 0 = keep (set by the bank's policy)
    # ── Call audit: the call record (services/callrecords.py) ──
    export_calls: bool = True  # after each call, write its full record (JSON) to data_dir/call_records, or S3 with file_store=s3
    call_idle_min: int = 30  # a call with no new turn for this long (a dropped call, an idle chat) is exported too
    call_rows_days: float = 0  # remove a call's turn and event rows from Postgres this many days after export (the record and the
    #                          sessions row stay); 0 = keep them (laptop). Production: e.g. 7, so Postgres does not grow with calls

    # ── Personal questions (MVP 2): mock core banking + caller verification ──
    policy_pack: bool = True  # add seed/service-policies.md (synthetic, labelled) to the knowledge base at startup
    desk_hours: str = "00:00-23:59"  # when the agent desk is staffed (fraud is always 24x7); e.g. "08:00-20:00"
    handoff_wait_s: int = 180  # on hold this long with nobody picking up -> a callback is booked instead
    mock_bank: bool = False  # true = start the embedded mock bank (seeded demo customers); false = no mock bank
    bank_provider: str = "http"  # http (the bank's systems over HTTP) | mock (in-process mock, no HTTP; tests) | off
    bank_base_url: str = ""  # http with MOCK_BANK=false: AU's (or a separately started mock) gateway; empty = no bank
    bank_service_token: SecretStr = SecretStr("")  # brain -> bank systems; empty = random for this process (embedded mock bank)
    bank_token_secret: SecretStr = SecretStr("")  # signs customer-scoped tokens; empty = random for this process
    bank_token_ttl_s: int = 900  # customer token lifetime (about the length of a call)
    bank_timeout_s: float = 3.0  # per bank call; reads retry once, writes retry with the same Idempotency-Key
    mockbank_port: int = 0  # embedded mock bank: 0 = any free port; set 8100 to browse its /docs
    mockbank_latency_ms: str = "5-25"  # simulated time per bank call
    mock_bank_fail: str = ""  # fault injection, e.g. "cards:lost_response,cbs:latency=400"; or read | card_update | all
    bank_data_file: Path = ROOT.parent / "Sample Questions" / "Inbound_Voice_Agent_Dummy_Data.xlsx"  # "" = off
    demo_today: date = Field(default_factory=date.today)  # "today" for date questions; the mock bank is seeded relative to it
    otp_delivery: str = "simulated"  # simulated = the code is shown in the test UI (dev only) | sms (gateway, later)
    otp_ttl_s: int = 300
    otp_max_attempts: int = 3  # wrong codes before verification locks for the session
    otp_max_sends: int = 3
    auth_idle_s: int = 600  # verification ends after this much inactivity
    demo_callers: bool = True  # GET /v1/demo/callers lists test customers for the UI's "calling from" picker

    # ── Call metrics: the cost estimate on /calls (rupees; 0 = price not set, that part is left out and listed) ──
    price_llm_input_per_m: float = 0.0  # per million prompt tokens (not served from the cache)
    price_llm_cached_input_per_m: float = 0.0  # per million prompt tokens served from the provider's cache
    price_llm_output_per_m: float = 0.0  # per million completion tokens (reasoning included)
    price_tts_per_1k_chars: float = 0.0  # Sarvam Bulbul v4-flash: Rs 2 per 1,000 characters (its price page; check yours)
    price_stt_per_hour: float = 0.0  # per hour of caller speech

    # ── PII model (pii_guard_v1: regex + checksums + the Chitragupta NER model, ONNX on the CPU) ──
    # Off: our own rules mask caller text before the LLM (services/privacy.py). On: the model also finds names,
    # addresses and other IDs, and our rules still run after it. Fails closed: if the model fails, the LLM is not called.
    pii_guard: bool = False
    pii_guard_dir: Path = ROOT.parent / "utils" / "pii_guard_v1"  # the folder as delivered (pii_guard/ and models/chitragupta/)
    pii_model_dir: Path | None = None  # empty = <pii_guard_dir>/models/chitragupta
    pii_threshold: float = 0.5  # the model's confidence threshold (the guard's owner sets it; do not tune here)
    pii_threads: int = 2  # ONNX Runtime CPU threads; never 0 (= every core): it would take cores from the search and audio models

    # ── API / ops ──
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"  # the test UI (comma-separated); "" = none
    session_tokens_required: bool = True  # disable only in the isolated legacy test fixture
    card_actions_enabled: bool = True  # operator stop switch; restart to change environment settings
    knowledge_answers_enabled: bool = True
    rate_limit_per_min: int = 120  # per client, on /v1/ask and voice endpoints; 0 = off
    log_level: str = "INFO"
    log_console: str = "text"  # text (readable) | json (for log shippers); logs/app.jsonl is always JSON
    log_dir: Path = ROOT / "logs"
    worker_poll_s: float = 1.0

    @model_validator(mode="after")
    def _resolve_rerank(self):
        if isinstance(self.rerank, str):
            value = self.rerank.strip().lower()
            if value in ("true", "1", "yes", "on"):
                self.rerank = True
            elif value in ("false", "0", "no", "off"):
                self.rerank = False
            elif value == "auto":
                self.rerank = _gpu_search(self)
            else:
                raise ValueError(f"RERANK must be auto, true or false (got '{self.rerank}')")
        return self

    @property
    def files_dir(self) -> Path:
        return self.data_dir / "files"


def _gpu_search(s: "Settings") -> bool:
    """Is there a GPU for the search models? A remote search server is a GPU by design; locally, ONNX is CPU-only,
    DEVICE=cpu/cuda says so, and DEVICE=auto asks PyTorch (the same check the model loader makes)."""
    if s.search_provider in ("http", "sagemaker"):
        return True
    if s.search_runtime == "onnx" or s.device == "cpu":
        return False
    if s.device == "cuda":
        return True
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:  # no PyTorch, or a broken CUDA install: treat as CPU
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
