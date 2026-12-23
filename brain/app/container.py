"""Composition root: the one place that decides which adapter implements each port.

Providers are picked by config (`.env`); tests pass their own adapters through `overrides`.
With VOICE_ENABLED=false nothing voice-related is imported or loaded (brain-only mode).
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.adapters.parsers import ParserRouter
from app.adapters.storage import LocalFileStore, S3FileStore
from app.config import ROOT, Settings
from app.db import Database
from app.logs import log
from app.ports import LLM, STT, TTS, VAD, Bank, Embedder, FileStore, Reranker
from app.services.audit import AuditStore
from app.services.auth import AuthService
from app.services.callrecords import CallRecords
from app.services.conversation import Conversation
from app.services.desk import HandoffService, LocalServiceDesk
from app.services.documents import DocumentService
from app.services.evals import EvalRunner
from app.services.journeys import Journeys
from app.services.recordings import RecordingStore
from app.services.releases import Releases
from app.services.review import ReviewService
from app.services.summary import Summariser
from app.services.retrieval import Retriever
from app.services.store import TraceStore
from app.services.worker import IngestWorker

logger = logging.getLogger(__name__)


@dataclass
class VoiceRuntime:
    stt: STT
    tts: TTS
    vad_factory: Callable[[], VAD]  # VAD models are stateful: one per call
    phrases: object  # PhraseCache

    async def warm(self) -> None:
        """Open the speech providers' connections when a call starts (saves a TLS handshake on the first turn)."""
        await asyncio.gather(*(p.warm() for p in (self.stt, self.tts) if hasattr(p, "warm")))

    async def close(self) -> None:
        for p in (self.stt, self.tts):
            if hasattr(p, "close"):
                await p.close()


@dataclass
class Container:
    settings: Settings
    db: Database
    embedder: Embedder
    reranker: Reranker
    llm: LLM
    documents: DocumentService
    worker: IngestWorker
    traces: TraceStore
    retriever: Retriever
    conversation: Conversation
    evals: EvalRunner
    voice: VoiceRuntime | None = None
    bank: Bank | None = None  # MVP 2 (personal questions); None = switched off
    auth: AuthService | None = None
    audit: AuditStore | None = None
    recordings: RecordingStore | None = None
    service_desk: LocalServiceDesk | None = None
    handoffs: HandoffService | None = None
    bank_server: object | None = None  # the embedded mock bank systems, stopped on close
    reviews: ReviewService | None = None
    summariser: Summariser | None = None
    call_records: CallRecords | None = None
    releases: Releases | None = None  # the journey catalogue's releases (what /journeys edits)
    # The LLM for work no caller waits on (call judge, hand-over summary, copilot, translations): never hedged.
    # The same object as `llm` when hedging is off or the LLM was given (tests).
    background_llm: LLM | None = None

    async def close(self) -> None:
        self.worker.stop()
        if self.releases:
            self.releases.stop()
        if self.call_records:
            self.call_records.stop()
        if hasattr(self.llm, "close"):
            await self.llm.close()
        if self.background_llm is not None and self.background_llm is not self.llm and hasattr(self.background_llm, "close"):
            await self.background_llm.close()
        if self.voice:
            await self.voice.close()
        if self.bank_server is not None:
            self.bank_server.close()
        if hasattr(self.bank, "close"):
            self.bank.close()
        if hasattr(self.embedder, "client"):  # search server connections (SEARCH_PROVIDER=http)
            self.embedder.client.close()
        self.db.close()


def build_llm(s: Settings, hedge: bool = True) -> LLM:
    """`hedge=False`: no second copy when the first word is slow (adapters/bedrock.py), for calls no caller waits on."""
    llm = _build_provider(s, hedge)
    if s.llm_fallback:
        from app.adapters.resilient import ResilientLLM

        llm = ResilientLLM(llm, json.loads(s.llm_fallback))
    if s.llm_replay_dir:
        from app.adapters.replay import ReplayLLM

        llm = ReplayLLM(llm, s.llm_replay_dir)
    return llm


def _build_provider(s: Settings, hedge: bool = True) -> LLM:
    if s.llm_provider == "bedrock":
        from app.adapters.bedrock import BedrockLLM

        # "low" for the calls that pass no effort (hand-over summary, judge); understanding and answers pass their own
        return BedrockLLM(s.aws_region, s.llm_timeout_s, api_key=s.aws_bearer_token_bedrock.get_secret_value(),
                          idle_reset_s=s.llm_idle_reset_s, hedge_after_s=s.llm_hedge_after_ms / 1000 if hedge else 0.0,
                          stream_api=s.bedrock_stream_api, cache_mode=s.bedrock_cache_mode,
                          reasoning_summary=s.llm_reasoning_summary)
    if s.llm_provider == "openai":
        from app.adapters.llm import OpenAICompatibleLLM

        return OpenAICompatibleLLM(s.llm_base_url, s.groq_api_key.get_secret_value(), s.llm_timeout_s,
                                   retry_budget_s=s.llm_retry_budget_s)
    raise ValueError(f"unknown LLM_PROVIDER '{s.llm_provider}' (use openai or bedrock)")


def build_store(s: Settings) -> FileStore:
    if s.file_store == "s3":
        return S3FileStore(s.s3_bucket, s.s3_prefix, s.aws_region, s.s3_endpoint_url)
    if s.file_store == "local":
        return LocalFileStore(s.files_dir)
    raise ValueError(f"unknown FILE_STORE '{s.file_store}' (use local or s3)")


def build_recording_files(s: Settings) -> FileStore:
    """Where encrypted call recordings are kept: data_dir/recordings on this machine (laptop; Docker with a volume),
    or <S3_PREFIX>recordings/ in the bucket (AWS), so they survive restarts and deploys and every copy can play them."""
    if s.file_store == "s3":
        if s.record_calls and not s.recording_key.get_secret_value():
            # the dev fallback (a key file on local disk) would be lost with the container, and with it every recording
            raise ValueError("RECORDING_KEY is required when FILE_STORE=s3 and RECORD_CALLS=true "
                             "(base64 of 32 random bytes, from the key vault)")
        return S3FileStore(s.s3_bucket, s.s3_prefix + "recordings/", s.aws_region, s.s3_endpoint_url)
    if s.file_store == "local":
        return LocalFileStore(s.data_dir / "recordings")
    raise ValueError(f"unknown FILE_STORE '{s.file_store}' (use local or s3)")


def build_call_record_files(s: Settings) -> FileStore:
    """Where the call records go (services/callrecords.py): data_dir/call_records, or <S3_PREFIX>call_records/ in the
    bucket (Object Lock and versioning are set on the bucket, not here)."""
    if s.file_store == "s3":
        return S3FileStore(s.s3_bucket, s.s3_prefix + "call_records/", s.aws_region, s.s3_endpoint_url)
    if s.file_store == "local":
        return LocalFileStore(s.data_dir / "call_records")
    raise ValueError(f"unknown FILE_STORE '{s.file_store}' (use local or s3)")


def build_search(s: Settings) -> tuple[Embedder, Reranker]:
    """The embedder and reranker: loaded in this process (local), on our GPU search server (http), or on a SageMaker
    endpoint running the same server image (sagemaker). Same model code everywhere, so no re-indexing on a switch.
    RERANK=false: the reranker model is not loaded at all (NoReranker)."""
    from app.adapters.models import NoReranker

    if s.search_provider in ("http", "sagemaker"):
        from app.adapters.search_http import HttpEmbedder, HttpReranker, SageMakerSearchClient, SearchClient

        same = {"embed_model": s.embed_model, "dim": s.embed_dim, "rerank_model": s.rerank_model,
                "timeout_s": s.search_timeout_s, "ingest_timeout_s": s.search_ingest_timeout_s}
        client = SageMakerSearchClient(s.sagemaker_endpoint, s.aws_region, **same) if s.search_provider == "sagemaker" \
            else SearchClient(s.search_url, s.search_token.get_secret_value(), **same)
        if client.try_verify() and s.rerank:  # wakes the server's GPU too, like the local warm-up below
            client.post("/v1/rerank", {"query": "warm up", "passages": ["warm up"]})
        return HttpEmbedder(client), (HttpReranker(client) if s.rerank else NoReranker())
    if s.search_provider != "local":
        raise ValueError(f"unknown SEARCH_PROVIDER '{s.search_provider}' (use local, http or sagemaker)")
    models_dir = ROOT / "models"
    if s.search_runtime == "onnx":  # the same models as ONNX files, on the CPU (ADR 0029)
        from app.adapters.models import OnnxEmbedder, OnnxReranker

        embedder = OnnxEmbedder(s.embed_model, s.embed_dim, models_dir=models_dir, threads=s.search_threads)
        reranker = OnnxReranker(s.rerank_model, s.rerank_max_tokens, models_dir=models_dir, threads=s.search_threads)             if s.rerank else NoReranker()
    elif s.search_runtime == "torch":
        from app.adapters.models import CrossEncoderReranker, TransformerEmbedder

        if s.search_threads > 0:  # PyTorch on the CPU uses every core by default; leave some for the call audio
            import torch

            torch.set_num_threads(s.search_threads)

        embedder = TransformerEmbedder(s.embed_model, s.embed_dim, s.device, models_dir=models_dir)
        reranker = CrossEncoderReranker(s.rerank_model, s.device, s.rerank_max_tokens, models_dir=models_dir) \
            if s.rerank else NoReranker()
    else:
        raise ValueError(f"unknown SEARCH_RUNTIME '{s.search_runtime}' (use torch or onnx)")
    # The first runs are slow (memory set-up, model pages read in); pay that at startup, not on the first question.
    # Real questions, not "warm up": they use the token lengths and many of the words callers use. The times are logged:
    # the first against the last shows how much warming there was, and a slow last one means the machine is slow.
    took = []
    for question in WARM_QUESTIONS:
        t = time.perf_counter()
        embedder.embed_query(question)
        took.append(round((time.perf_counter() - t) * 1000))
    reranker.score(WARM_QUESTIONS[0], [WARM_QUESTIONS[1]])
    logger.info("search model warm-up", extra={"data": {"runtime": s.search_runtime, "threads": s.search_threads,
                                                         "embed_ms": took}})
    return embedder, reranker


WARM_QUESTIONS = (
    "What is the minimum balance for a savings account?",
    "fixed deposit FD senior citizen interest rate",
    "debit card annual fee charges and how to block a lost card",
    "home loan EMI foreclosure charges and prepayment rules",
    "credit card statement due date late payment fee",
    "savings account minimum balance AMB average monthly balance",
)


def build_stt(s: Settings, provider: str) -> STT:
    from app.voice.providers import GroqSTT, SarvamRealtimeSTT, SarvamSTT

    if provider == "groq":
        return GroqSTT(s.groq_api_key.get_secret_value(), s.llm_base_url, s.stt_model, vocabulary=s.stt_vocabulary)
    if provider in ("sarvam", "sarvam_realtime"):
        from app.voice.vocab import terms_for

        terms = terms_for(s.stt_vocabulary) if s.stt_vocabulary != "none" else []
        if provider == "sarvam_realtime":  # WebSocket, streamed while the caller speaks (the Pipecat engine's API)
            return SarvamRealtimeSTT(s.sarvam_api_key.get_secret_value(), s.sarvam_stt_model, s.sarvam_stt_mode,
                                     keyterms=terms, stream_type=s.sarvam_stt_stream)
        return SarvamSTT(s.sarvam_api_key.get_secret_value(), s.sarvam_stt_model, s.sarvam_stt_mode, keyterms=terms)
    raise ValueError(f"unknown STT_PROVIDER '{provider}' (use groq, sarvam or sarvam_realtime)")


def build_tts(s: Settings, provider: str) -> TTS:
    from app.voice.providers import EdgeTTS

    if provider == "edge":
        return EdgeTTS({"en": s.tts_voice_en, "hi": s.tts_voice_hi, "hinglish": s.tts_voice_hinglish}, s.audio_rate,
                       s.tts_speed_pct)
    if provider in ("sarvam", "sarvam_ws"):
        return build_sarvam_tts(s, s.sarvam_tts_model, websocket=provider == "sarvam_ws")
    raise ValueError(f"unknown TTS_PROVIDER '{provider}' (use edge, sarvam or sarvam_ws)")


def build_sarvam_tts(s: Settings, model: str, websocket: bool = False) -> TTS:
    """Bulbul with the voices that fit `model`: personas per language for v4, one bare name for v3 / v2.
    websocket=True: one WebSocket per call (the Pipecat engine's API) instead of HTTP streaming per sentence."""
    from app.voice.providers import SarvamTTS, SarvamWebSocketTTS

    if model.startswith("bulbul:v4"):
        speakers = dict(pair.split(":", 1) for pair in s.sarvam_v4_speakers.replace(" ", "").split(",") if ":" in pair)
    else:
        speakers = {lang: s.sarvam_speaker for lang in ("en", "hi", "hinglish")}
    kind = SarvamWebSocketTTS if websocket else SarvamTTS
    return kind(s.sarvam_api_key.get_secret_value(), s.audio_rate, model, speakers, pace=s.sarvam_pace)


def build_voice(s: Settings) -> VoiceRuntime:
    from app.voice.fallback import FallbackSTT, FallbackTTS
    from app.voice.phrases import PhraseCache
    from app.voice.providers import SileroVAD

    stt, tts = build_stt(s, s.stt_provider), build_tts(s, s.tts_provider)
    if s.speech_fallback:  # a paid provider gets the free one behind it (app/voice/fallback.py)
        if s.stt_provider != "groq" and s.groq_api_key.get_secret_value():
            stt = FallbackSTT(stt, build_stt(s, "groq"))
        if s.tts_provider != "edge":
            tts = FallbackTTS(tts, build_tts(s, "edge"))
    SileroVAD(s.audio_rate)  # load once now so the first call doesn't pay for it
    return VoiceRuntime(stt, tts, lambda: SileroVAD(s.audio_rate), PhraseCache(tts, s.data_dir / "tts-cache"))


def build_bank(s: Settings, db: Database) -> tuple[Bank | None, object | None]:
    """The bank's systems, and the embedded mock bank server if one was started. AU's real APIs: a new adapter, same port."""
    if s.bank_provider == "off":
        return None, None
    if s.bank_provider == "http":
        if s.mock_bank:  # MOCK_BANK=true: the embedded mock bank, seeded with the demo customers
            from app.mockbank.server import start_embedded

            server, bank = start_embedded(db, s)
            return bank, server
        if s.bank_base_url:  # AU's gateway, or a separately started mock bank
            from app.adapters.http_bank import HttpBank

            return HttpBank(s.bank_base_url, s.bank_service_token.get_secret_value(),
                            s.bank_token_secret.get_secret_value().encode(), timeout_s=s.bank_timeout_s,
                            token_ttl_s=s.bank_token_ttl_s), None
        logger.warning("no bank systems: MOCK_BANK=false and BANK_BASE_URL is empty; personal questions go to a person")
        return None, None
    if s.bank_provider != "mock":
        raise ValueError(f"unknown BANK_PROVIDER '{s.bank_provider}' (use http, mock or off)")
    from app.adapters.mock_corebank import MockCoreBank

    workbook = s.bank_data_file if str(s.bank_data_file) and s.bank_data_file.is_file() else None
    return MockCoreBank(db, workbook, s.demo_today, fail=s.mock_bank_fail), None


def _load_policy_pack(documents: DocumentService) -> None:
    """The synthetic service-policy document (seed/service-policies.md) joins the knowledge base once. If it was
    ever added (even if later deleted or replaced on the KB page), it is left alone."""
    path = ROOT / "seed" / "service-policies.md"
    title = "Service policies (synthetic)"
    if not path.is_file() or any(d["title"] == title for d in documents.list_documents(include_deleted=True)):
        return
    try:
        documents.upload(path.name, path.read_bytes(), title=title, category="policy")
    except Exception:  # never block startup on this
        logger.exception("policy pack not loaded")


def build(settings: Settings, *, start_worker: bool = True, overrides: dict | None = None,
          golden_dir: Path | None = None, reports_dir: Path | None = None) -> Container:
    t = time.perf_counter()
    o = overrides or {}
    if settings.use_system_certs:  # before any HTTPS client exists (Sarvam, Bedrock, Groq, edge-tts)
        import truststore

        truststore.inject_into_ssl()
    db = Database(settings.database_url, settings.data_dir, settings.vector_store)

    if "embedder" in o:
        embedder, reranker = o["embedder"], o["reranker"]
    else:
        embedder, reranker = build_search(settings)
    llm = o.get("llm") or build_llm(settings)
    # Hedging (a second copy of a slow request) is for the caller's wait only. The call judge runs after hang-up on the
    # whole transcript: hedged, its second copy was the costliest one sent, for nobody (first office test, 18 Dec).
    hedged = "llm" not in o and settings.llm_provider == "bedrock" and settings.llm_hedge_after_ms > 0
    background_llm = build_llm(settings, hedge=False) if hedged else llm
    store = o.get("store") or build_store(settings)
    voice = o.get("voice") or (build_voice(settings) if settings.voice_enabled else None)
    bank, bank_server = (o["bank"], None) if "bank" in o else build_bank(settings, db)

    vectors = None
    if settings.vector_store == "numpy":  # a Postgres without pgvector (services/vectors.py)
        from app.services.vectors import NumpyVectors

        db.ensure_plain_embeddings()
        vectors = NumpyVectors(embedder.name, embedder.dim)
        vectors.sync(db)
    elif settings.vector_store != "pgvector":
        raise ValueError(f"unknown VECTOR_STORE '{settings.vector_store}' (use pgvector or numpy)")
    else:
        db.ensure_vector_index(embedder.name, embedder.dim)
    documents = DocumentService(db, store, ParserRouter(), embedder, settings, vectors)
    worker = IngestWorker(db, documents, settings.worker_poll_s)
    traces = TraceStore(db)
    retriever = Retriever(db, embedder, reranker, settings, vectors)
    auth = AuthService(db, bank, settings) if bank else None
    audit = AuditStore(db)
    call_records = CallRecords(db, audit, o.get("call_record_files") or build_call_record_files(settings), settings)
    audit.records = call_records
    audit.prices = {"llm_input_per_m": settings.price_llm_input_per_m, "llm_output_per_m": settings.price_llm_output_per_m,
                    "llm_cached_input_per_m": settings.price_llm_cached_input_per_m,
                    "tts_per_1k_chars": settings.price_tts_per_1k_chars, "stt_per_hour": settings.price_stt_per_hour}
    recordings = RecordingStore(db, settings, o.get("recording_files") or build_recording_files(settings))
    service_desk = LocalServiceDesk(db, settings.demo_today)
    handoffs = HandoffService(db, settings)
    ticket_desk = service_desk
    if hasattr(bank, "http"):  # tickets go through the CRM system's API
        from app.adapters.http_bank import HttpServiceDesk

        ticket_desk = HttpServiceDesk(bank)
    journeys = Journeys(bank, auth, ticket_desk, handoffs, audit, settings) if auth else None
    conversation = Conversation(llm, retriever, traces, settings, auth, audit, journeys)
    reviews = ReviewService(db, audit, background_llm, settings)
    summariser = Summariser(background_llm, settings.understand_model, audit, handoffs)
    conversation.summariser = summariser
    if settings.agent_engine == "vaani":  # the one-call agent (agent/turn.py, ADR 0040); v1 keeps everything else
        from app.agent.turn import Agent

        conversation.agent = Agent(llm, retriever, settings, auth, journeys, traces, auth_step=conversation._auth_step,
                                   settle_step=conversation._settle_step)
    if settings.pii_guard:  # loads the model once (seconds) and warms it up; a missing model stops the start
        from app.adapters.pii_model import PIIModelMasker

        conversation.masker = PIIModelMasker(settings)
    releases = Releases(db, background_llm, settings, bank)  # the bank: draft tests read the synthetic customers
    conversation.releases = releases
    try:  # what the product manager made live; without the database the catalogue as shipped in git is used
        releases.load()
    except Exception:
        logger.exception("content releases not loaded: using brain/content as shipped")
    evals = EvalRunner(db, conversation, traces, settings, golden_dir or settings.test_packs_dir,
                       reports_dir or settings.data_dir / "testruns" / "golden-reports")
    if settings.policy_pack and start_worker:
        _load_policy_pack(documents)
    if start_worker:
        worker.start()
        call_records.start()
        releases.start()
    log(logger, "container ready", llm=settings.llm_provider, engine=settings.agent_engine, voice=bool(voice), device=getattr(embedder, "device", "-"),
        startup_ms=round((time.perf_counter() - t) * 1000))
    return Container(settings, db, embedder, reranker, llm, documents, worker, traces, retriever, conversation, evals, voice,
                     bank, auth, audit, recordings, service_desk, handoffs, bank_server, reviews, summariser, call_records,
                     releases, background_llm)
