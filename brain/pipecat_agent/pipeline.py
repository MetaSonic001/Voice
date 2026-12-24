"""One call's Pipecat pipeline, built from the settings.

    transport.input()  (+ noise filter: none | RNNoise | Hush | Krisp)
    -> VADProcessor(Silero)                (every mode; in sarvam_vad mode only a sensor: levels, timing, noise)
    -> speech-to-text                      (Sarvam Saaras realtime WebSocket | Sarvam REST | Whisper)
    -> UserTurnProcessor                   (Pipecat's turn strategies: Smart Turn v3 | silence | Sarvam VAD)
    -> TurnTaker                           (our call manners + the brain link)
    -> Sarvam Bulbul WebSocket TTS         (voice and language switched per sentence)
    -> transport.output()  (+ CallMixer: ducking, hold music, desk audio, recording tap)
"""

import asyncio
import threading
import time

from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import TTSUpdateSettingsFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.transcriptions.language import Language
from pipecat.turns.user_start import (
    ExternalUserTurnStartStrategy,
    TranscriptionUserTurnStartStrategy,
    VADUserTurnStartStrategy,
)
from pipecat.turns.user_stop import (
    ExternalUserTurnStopStrategy,
    SpeechTimeoutUserTurnStopStrategy,
    TurnAnalyzerUserTurnStopStrategy,
)
from pipecat.turns.user_turn_processor import UserTurnProcessor
from pipecat.turns.user_turn_strategies import UserTurnStrategies

from pipecat_agent.assets import hint_for, terms_for
from pipecat_agent.config import Settings
from pipecat_agent.turn_taker import TurnTaker

VAD_STOP_SECS = 0.2  # Pipecat's recommended Silero stop time with turn strategies
TTS_LANG = {"en": Language.EN_IN, "hi": Language.HI_IN, "hinglish": Language.HI_IN}  # as the brain's Sarvam adapter


def make_vad(s: Settings) -> SileroVADAnalyzer:
    return SileroVADAnalyzer(sample_rate=s.audio_rate, params=VADParams(start_secs=s.vad_start_ms / 1000,
                                                                       stop_secs=VAD_STOP_SECS))


def make_stt(s: Settings):
    if s.stt_provider == "whisper":  # any OpenAI-compatible transcription API (a developer's own machine)
        from pipecat.services.openai.stt import OpenAISTTService

        return OpenAISTTService(api_key=s.llm_api_key.get_secret_value(), base_url=s.llm_base_url,
                                settings=OpenAISTTService.Settings(model=s.stt_model, prompt=hint_for(s.stt_vocabulary)),
                                include_prob_metrics=True, push_empty_transcripts=True)
    if s.stt_provider == "sarvam_http":  # per utterance, like the built-in engine (for comparison)
        from pipecat.services.sarvam.stt import SarvamHttpSTTService

        return SarvamHttpSTTService(api_key=s.sarvam_api_key.get_secret_value(), mode=s.sarvam_stt_mode,
                                    keyterms=terms_for(s.stt_vocabulary)[:50], sample_rate=s.audio_rate)
    from pipecat.services.sarvam.stt import SarvamRealtimeSTTService

    from pipecat_agent.stt import PrerollSarvamSTT

    return PrerollSarvamSTT(
        preroll_ms=s.stt_preroll_ms, api_key=s.sarvam_api_key.get_secret_value(), sample_rate=s.audio_rate,
        endpointing="vad" if s.turn_mode == "sarvam_vad" else "manual",
        keyterms=terms_for(s.stt_vocabulary)[:50], should_interrupt=s.barge_in == "pipecat",
        settings=SarvamRealtimeSTTService.Settings(model=s.sarvam_stt_model, language=None, mode=s.sarvam_stt_mode,
                                                   stream_type=s.sarvam_stt_stream, **sarvam_vad_tuning(s)))


def sarvam_vad_tuning(s: Settings) -> dict:
    """turn_mode=sarvam_vad: optional tuning of Sarvam's own end-of-speech detection (unset = Sarvam's defaults)."""
    if s.turn_mode != "sarvam_vad":
        return {}
    out = {}
    if s.sarvam_vad_silence_ms > 0:
        out["silence_duration_ms"] = s.sarvam_vad_silence_ms
    if 0 < s.sarvam_vad_threshold < 1:
        out["threshold"] = s.sarvam_vad_threshold
    return out


def make_tts(s: Settings, language: str = "hi"):
    from pipecat.services.sarvam.tts import SarvamTTSService

    from pipecat_agent.tts import SteadySarvamTTS

    return SteadySarvamTTS(api_key=s.sarvam_api_key.get_secret_value(), sample_rate=s.audio_rate,
                            settings=SarvamTTSService.Settings(model=s.sarvam_tts_model, voice=_speaker(s, language),
                                                               language=TTS_LANG.get(language, Language.EN_IN),
                                                               pace=s.sarvam_pace))


def _speaker(s: Settings, language: str) -> str:
    speakers = s.speakers
    return speakers.get(language) or speakers.get("en") or next(iter(speakers.values()))


def tts_switch(s: Settings):
    """Before a sentence in another language: change the voice and language without reconnecting."""
    from pipecat.services.sarvam.tts import SarvamTTSService

    def switch(language: str):
        return TTSUpdateSettingsFrame(delta=SarvamTTSService.Settings(voice=_speaker(s, language),
                                                                     language=TTS_LANG.get(language, Language.EN_IN)))

    return switch


def make_filter(s: Settings):
    if s.noise_filter == "rnnoise":
        from pipecat.audio.filters.rnnoise_filter import RNNoiseFilter

        return RNNoiseFilter()
    if s.noise_filter == "hush":
        from pipecat_agent.hush import HushFilter

        return HushFilter(s.hush_lib_path, s.hush_model_path)
    if s.noise_filter == "krisp":
        from pipecat.audio.filters.krisp_viva_filter import KrispVivaFilter

        return KrispVivaFilter()  # needs KRISP_VIVA_FILTER_MODEL_PATH and KRISP_VIVA_API_KEY (a Krisp licence)
    return None


def make_turn_strategies(s: Settings, smart_turn=None) -> UserTurnStrategies:
    interrupt = s.barge_in == "pipecat"  # classify: TurnTaker decides; pipecat: any speech stops the agent at once
    if s.turn_mode == "sarvam_vad":
        return UserTurnStrategies(start=[ExternalUserTurnStartStrategy(enable_interruptions=interrupt)],
                                  stop=[ExternalUserTurnStopStrategy(timeout=0.2)])
    start = [VADUserTurnStartStrategy(enable_interruptions=interrupt),
             TranscriptionUserTurnStartStrategy(enable_interruptions=interrupt)]
    if s.turn_mode == "silence":
        stop = [SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=max(0.1, s.end_silence_ms / 1000 - VAD_STOP_SECS))]
    else:
        stop = [TurnAnalyzerUserTurnStopStrategy(turn_analyzer=smart_turn or make_smart_turn(s))]
    return UserTurnStrategies(start=start, stop=stop)


def watch_turns(analyzer) -> dict:
    """Record what Smart Turn decided, for the turn's timings: its verdict on the last pause ("complete" or
    "incomplete"), how sure it was, how long the model took, and whether its silence fallback (stop_secs) ended the turn.
    Wraps the analyzer's two methods on this instance only; Pipecat's own behaviour is unchanged."""
    info: dict = {}
    analyze, append = analyzer.analyze_end_of_turn, analyzer.append_audio

    async def analyze_end_of_turn():
        state, result = await analyze()
        if result is None and "fallback_at" in info:
            # Pipecat calls this once more after the silence fallback ended the turn (no model run, no result). Keep
            # the model's own verdict ("incomplete") and the fallback mark: overwriting them hid every fallback (13 Dec)
            return state, result
        info.update(verdict=str(getattr(state, "name", state)).lower(), verdict_at=time.monotonic(),
                    prob=getattr(result, "probability", None), model_ms=getattr(result, "e2e_processing_time_ms", None))
        info.pop("fallback_at", None)
        return state, result

    def append_audio(buffer: bytes, is_speech: bool):
        state = append(buffer, is_speech)
        if str(getattr(state, "name", state)).upper() == "COMPLETE":  # silence reached stop_secs: the fallback ended it
            info["fallback_at"] = time.monotonic()
        return state

    analyzer.analyze_end_of_turn, analyzer.append_audio = analyze_end_of_turn, append_audio
    return info


def make_smart_turn(s: Settings):
    from pipecat.audio.turn.smart_turn.base_smart_turn import SmartTurnParams
    from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3

    return LocalSmartTurnAnalyzerV3(params=SmartTurnParams(stop_secs=(s.smart_turn_stop_ms or s.incomplete_wait_ms) / 1000))


async def call_models(s: Settings) -> dict:
    """Silero and Smart Turn for one call, built off the event loop. Each opens an ONNX model (0.1-0.3 s each on the
    owner's laptop, more on a busy or cold machine). Built on the loop, they froze every live call's audio and the
    brain's requests meanwhile (first office test after hedging, 18 Dec: a 7.2 s call set-up, /alerts 735 ms)."""
    def make() -> dict:
        return {"vad": make_vad(s), "smart_turn": make_smart_turn(s) if s.turn_mode == "smart_turn" else None}

    return await asyncio.to_thread(make)


def warm(s: Settings) -> None:
    """At start-up, in a background thread: the first call no longer pays for loading the speech services' code and
    opening the ONNX models from a cold disk. Nothing is kept and nothing connects; any failure is only logged."""
    began = time.perf_counter()
    for name, make in (("stt", lambda: make_stt(s)), ("tts", lambda: make_tts(s)), ("vad", lambda: make_vad(s)),
                       ("smart_turn", lambda: make_smart_turn(s))):
        try:
            make()
        except Exception as e:  # noqa: BLE001 - warming is a nicety; the call builds its own objects anyway
            logger.debug(f"warm-up of {name} skipped: {type(e).__name__}")
    logger.info(f"voice engine warmed: warm_ms={round((time.perf_counter() - began) * 1000)}")


def start_warm(s: Settings) -> None:
    threading.Thread(target=warm, args=(s,), name="pipecat-warm", daemon=True).start()


def build(transport, s: Settings, link, ready: dict, mixer, *, stt=None, tts=None, vad=None, smart_turn=None,
          switch=None) -> tuple[PipelineWorker, TurnTaker]:
    language = ready.get("language", "hi")
    stt = stt or make_stt(s)
    tts = tts or make_tts(s, language)
    streaming = type(stt).__name__ in ("SarvamRealtimeSTTService", "PrerollSarvamSTT")
    turn_taker = TurnTaker(link=link, mixer=mixer, settings=s, vad_stop_secs=VAD_STOP_SECS,
                           tts_switch=switch if switch is not None else tts_switch(s), barge_mode=s.barge_in,
                           streaming_stt=streaming, greeting=ready.get("greeting"), session_id=ready.get("session_id", ""))
    turn_taker._tts_language = language
    if s.turn_mode == "smart_turn":  # the same analyzer instance goes into the turn strategies below
        smart_turn = smart_turn or make_smart_turn(s)
        if hasattr(smart_turn, "analyze_end_of_turn") and hasattr(smart_turn, "append_audio"):
            turn_taker.smart_turn_info = watch_turns(smart_turn)
    # Silero runs in every mode. With sarvam_vad, Sarvam decides where turns start and end, and Silero is only a sensor:
    # the caller's loudness (a TV vs the caller), when speech really stopped (timing), noise with no words, and the
    # VAD frames Pipecat's Sarvam service times its latency from.
    steps = [transport.input(), VADProcessor(vad_analyzer=vad or make_vad(s)), stt,
             UserTurnProcessor(user_turn_strategies=make_turn_strategies(s, smart_turn)), turn_taker, tts,
             transport.output()]
    worker = PipelineWorker(Pipeline(steps), params=PipelineParams(audio_in_sample_rate=s.audio_rate,
                                                                   audio_out_sample_rate=s.audio_rate,
                                                                   enable_metrics=True),
                            enable_rtvi=False, idle_timeout_secs=None, conversation_id=ready.get("session_id"))
    return worker, turn_taker
