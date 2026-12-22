"""Settings for the Pipecat voice engine (served by the brain, ADR 0038).

Read in this order (later wins): `brain/.env` (the one settings file, where the API keys live, AGENTS.md), then the
process environment. Names shared with the brain (SARVAM_API_KEY, STT_PROVIDER, END_SILENCE_MS...) mean the same
thing, so both voice engines are tuned from one file. Names starting PIPECAT_ are only for this engine.
"""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, SecretStr

BRAIN_DIR = Path(__file__).resolve().parents[1]

V4_SPEAKERS = "en:ishita_en_customer,hi:ishita_hi_banking,hinglish:ishita_enhi_customer"  # same as the brain's default


def _env() -> dict[str, str]:
    values: dict[str, str] = {}
    path = BRAIN_DIR / ".env"
    if path.exists():
        values.update({k.upper(): v for k, v in dotenv_values(path).items() if v is not None})
    values.update({k.upper(): v for k, v in os.environ.items()})
    return values


class Settings(BaseModel):
    # the brain link: the brain's own address (same process or the brain container in the same pod: loopback)
    brain_url: str = "http://127.0.0.1:8000"
    # only when it runs on its own (`python -m pipecat_agent`: a second container in the brain's pod, ADR 0038)
    host: str = "127.0.0.1"
    port: int = 8100
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"  # "" when the UI is on the same address
    max_live_calls: int = 9

    # speech providers (default: whatever the brain uses)
    # The brain's names work too: sarvam_realtime -> sarvam, sarvam_ws -> sarvam (both engines on the same sockets)
    stt_provider: str = "sarvam"  # sarvam (Saaras realtime WebSocket, streaming) | sarvam_http (REST, per utterance) | groq (Whisper)
    tts_provider: str = "sarvam"  # sarvam (Bulbul WebSocket, streaming)
    sarvam_api_key: SecretStr = SecretStr("")
    groq_api_key: SecretStr = SecretStr("")
    sarvam_stt_model: str = "saaras:v4"  # the brain's SARVAM_STT_MODEL: the same model in both engines
    sarvam_stt_mode: str = "codemix"
    sarvam_stt_stream: str = "fast"  # fast | balanced (the brain's SARVAM_STT_STREAM)
    sarvam_vad_silence_ms: int = 0  # turn_mode=sarvam_vad: Sarvam's end-of-speech silence; 0 = Sarvam's own default
    sarvam_vad_threshold: float = 0.0  # ... and its speech threshold (0-1); 0 = Sarvam's own default
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_v4_speakers: str = V4_SPEAKERS
    sarvam_speaker: str = "priya"  # bulbul:v3 voice
    sarvam_pace: float = 1.0
    stt_model: str = "whisper-large-v3-turbo"
    stt_vocabulary: str = "extended"

    # how a turn ends and how interruptions are handled (see README "Modes")
    turn_mode: str = "smart_turn"  # smart_turn | silence | sarvam_vad
    barge_in: str = "classify"  # classify (duck, then decide: noise / echo / "haan" / real) | pipecat (stop at once)
    noise_filter: str = "none"  # none | rnnoise | hush | krisp
    # Smart Turn's fallback when it hears "not finished": end anyway after this much silence (0 = INCOMPLETE_WAIT_MS).
    # 1500 (Dec 2026 bench, office laptop): pauses inside a question 17/24 kept whole vs 15/24 at 2500, and complete
    # questions end 0.5 s sooner on average (0.87 s vs 1.40 s)
    smart_turn_stop_ms: int = 1500
    incomplete_rule: bool = True  # "...and", "aur", "matlab": wait longer (our rule; on top of Smart Turn)
    hush_lib_path: str = ""  # NOISE_FILTER=hush: the Weya NC library (weya_nc.dll / libweya_nc.so), after security review
    hush_model_path: str = ""  # ... and its model bundle (advanced_dfnet16k_model_best_onnx.tar.gz)

    # timings: the brain's names and defaults
    audio_rate: int = 16000
    vad_start_ms: int = 200
    stt_preroll_ms: int = 600  # Sarvam realtime: audio kept from before Silero's "speech started" (stt.py); 0 = off
    end_silence_ms: int = 700
    incomplete_wait_ms: int = 2500
    # off: Smart Turn and the word rule above decide. llm: v1's understanding call also says whether the caller finished,
    # and the word rule is not used. Off since 22 Dec (owner): the Vaani engine never makes that call, so with llm nothing
    # held an unfinished sentence (call eacbecae), and each pause cost an extra v1 LLM call. llm was chosen on 13 Dec
    # with v1 (voice test pick-1); only use it with AGENT_ENGINE=v1.
    turn_completion: str = "off"
    bargein_min_ms: int = 350
    max_utterance_s: float = 30.0
    no_input_s: float = 8.0
    code_wait_s: float = 30.0
    handoff_wait_s: int = 180
    log_level: str = "INFO"

    # phone calls through the media gateway (gateway/: LiveKit server + LiveKit SIP, ADR 0037). Empty URL = off.
    livekit_url: str = ""  # e.g. ws://10.0.1.20:7880 (the gateway server); the service joins each call's room there
    livekit_api_key: SecretStr = SecretStr("")  # the gateway's key pair: signs room tokens, checks its webhooks
    livekit_api_secret: SecretStr = SecretStr("")
    # Only rooms the gateway's inbound dispatch rule makes are answered (gateway/setup_trunk.py: "call-"); a SIP
    # participant elsewhere (an outbound call, a test) is not a caller for this service
    phone_room_prefix: str = "call-"
    phone_language: str = "hi"  # the language a phone call starts in (the caller can switch; the brain follows)
    use_system_certs: bool = False  # the brain's setting: trust the OS certificate store (office proxy)

    @property
    def speakers(self) -> dict[str, str]:
        if self.sarvam_tts_model.startswith("bulbul:v4"):
            pairs = [p.split(":", 1) for p in self.sarvam_v4_speakers.split(",") if ":" in p]
            return {k.strip(): v.strip() for k, v in pairs}
        return {"en": self.sarvam_speaker, "hi": self.sarvam_speaker, "hinglish": self.sarvam_speaker}

    @property
    def link_url(self) -> str:
        return self.brain_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://") + "/api/v1/voice/link"


_FIELDS = {
    "brain_url": "PIPECAT_BRAIN_URL", "host": "PIPECAT_HOST", "port": "PIPECAT_PORT",
    "cors_origins": ("PIPECAT_CORS_ORIGINS", "CORS_ORIGINS"), "max_live_calls": "MAX_LIVE_CALLS",
    "stt_provider": ("PIPECAT_STT", "STT_PROVIDER"), "tts_provider": ("PIPECAT_TTS", "TTS_PROVIDER"),
    "turn_mode": "PIPECAT_TURN_MODE", "barge_in": "PIPECAT_BARGE_IN", "noise_filter": "PIPECAT_NOISE_FILTER",
    "incomplete_rule": "PIPECAT_INCOMPLETE_RULE", "smart_turn_stop_ms": "PIPECAT_SMART_TURN_STOP_MS", "hush_lib_path": "PIPECAT_HUSH_LIB", "hush_model_path": "PIPECAT_HUSH_MODEL",
    "sarvam_stt_stream": ("PIPECAT_SARVAM_STREAM", "SARVAM_STT_STREAM"), "log_level": "PIPECAT_LOG_LEVEL",
    "sarvam_vad_silence_ms": "PIPECAT_SARVAM_SILENCE_MS", "sarvam_vad_threshold": "PIPECAT_SARVAM_THRESHOLD",
    "phone_language": "PIPECAT_PHONE_LANGUAGE", "stt_preroll_ms": "PIPECAT_STT_PREROLL_MS", "phone_room_prefix": "PIPECAT_PHONE_ROOM_PREFIX",
}


def load(**overrides) -> Settings:
    env = _env()
    values: dict = {}
    for name in Settings.model_fields:
        keys = _FIELDS.get(name, name.upper())
        for key in (keys if isinstance(keys, tuple) else (keys,)):
            if env.get(key) not in (None, ""):
                values[name] = env[key]
                break
    values.update(overrides)
    s = Settings(**values)
    s.stt_provider = {"sarvam_realtime": "sarvam"}.get(s.stt_provider, s.stt_provider)
    if s.sarvam_stt_model not in ("saaras:v4", "saaras:v3"):  # the realtime socket serves these two
        s.sarvam_stt_model = "saaras:v4"
    if s.stt_provider not in ("sarvam", "sarvam_http", "groq"):  # the brain's "fake" or other values: fall back to the production one
        s.stt_provider = "sarvam"
    if s.tts_provider != "sarvam":
        s.tts_provider = "sarvam"  # Edge TTS (the brain's free dev voice) has no Pipecat service; Sarvam is the production voice
    if s.turn_mode == "sarvam_vad" and s.stt_provider != "sarvam":  # only the realtime service has Sarvam's VAD
        s.turn_mode = "smart_turn"
    return s


@lru_cache
def get_settings() -> Settings:
    return load()
