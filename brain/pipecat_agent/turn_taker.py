"""The call's manners, as one Pipecat processor: what to do when the caller speaks, stops, interrupts or goes quiet.

Pipeline: transport in (+ noise filter) -> Silero VAD -> speech-to-text -> UserTurnProcessor (Pipecat's turn
strategies: Smart Turn v3, or a silence timeout, or Sarvam's own VAD) -> **TurnTaker** -> text-to-speech -> transport
out (+ CallMixer).

Pipecat decides *when* a turn starts and ends. TurnTaker decides *what it means*, with the same rules as the built-in
engine (rules.py), and asks the brain (brain_link.py) for every answer:

- **A real turn** -> the brain's checked sentences, spoken one by one as they arrive.
- **Sounds unfinished** ("...and", "aur", "matlab") -> wait up to INCOMPLETE_WAIT_MS for the rest (on top of Smart Turn).
- **Noise** (empty text, a typical Whisper hallucination) -> ignored. **Unclear** -> "sorry, I didn't catch that".
- **While the agent talks** (barge-in, PIPECAT_BARGE_IN=classify): the agent's volume drops (never a silent gap). With
  a streaming STT, a stop word or 3+ real words stops it at once; otherwise, at the end of the caller's words:
  noise / its own echo / "haan", "hmm", "ok" -> full volume again; anything else -> stop, drop queued audio, answer.
  Speech much quieter than the caller's own voice (TV, people nearby) is ignored. Speech in the first 0.3 s of agent
  audio may be echo: no early stop, its words decide. Every dropped piece is kept in the call record (speech_dropped).
  PIPECAT_BARGE_IN=pipecat uses Pipecat's own behaviour instead: any speech stops the agent at once.
- **While the agent is still thinking, or the caller goes on within CONTINUE_MERGE_S of stopping** -> the rest of the
  same question: the old answer is dropped, the two parts become one question. Once the answer is playing and the
  caller had stopped for longer, what they say is a new turn on its own.
- **Keypad code** (page message or phone DTMF) -> straight to the brain's check; never STT, the LLM or the logs.
- **Silence** -> a reprompt after NO_INPUT_S (CODE_WAIT_S while a code is awaited), then goodbye and hang up.
- **Transfer** -> hold music with "thank you for waiting" every 30 s; the desk's person is bridged in; nobody within
  HANDOFF_WAIT_S -> a callback is booked and the call ends politely.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass, field

import numpy as np
from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    EndWorkerFrame,
    Frame,
    InputAudioRawFrame,
    InputDTMFFrame,
    InputTransportMessageFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
    OutputTransportMessageUrgentFrame,
    StartFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from pipecat_agent.rules import _BACKCHANNEL, classify_barge, incomplete, is_noise, unclear_speech, words

CODE_PENDING = {"otp_sent", "invalid"}
STOP_WORDS = {"stop", "wait", "ruko", "rukiye", "bas", "sorry", "no", "nahi",  # same as the built-in engine
              "रुको", "रुकिए", "बस", "नहीं", "स्टॉप", "वेट", "सॉरी"}  # Sarvam writes Hindi in Devanagari
DUCK_GAIN = 0.3
BARGE_GRACE_S = 0.3  # speech this soon after the agent starts may be its own echo: judged by its words, never dropped
BARGE_QUIET_RATIO = 0.25
CONTINUE_MERGE_S = 2.0  # the caller resumed this soon after they stopped: the rest of the same sentence, not a new one
EARLY_INTERRUPT_WORDS = 3  # streaming STT: this many real words while the agent talks = a real interruption
HOLD_MESSAGE_S = 30
STABLE_TEXT_S = 0.3  # TURN_COMPLETION=llm: words this fresh may still be followed by more of the same sentence
NOISE_WAIT_S = 1.2  # no words this long after a sound stopped = it was noise


@dataclass
class Turn:
    started: float = field(default_factory=time.monotonic)
    barge: bool = False  # the caller spoke while the agent was talking or thinking
    ignored: str = ""  # background: not treated as speech at all
    grace: bool = False  # began just as the agent started talking: could be its echo, so no early stop (words decide)
    interrupted: bool = False  # the agent was already stopped for this turn
    thinking_only: bool = False  # no answer heard yet, or the caller is going on with the same sentence: join the two
    parts: list[str] = field(default_factory=list)
    interim: str = ""
    no_speech: float = 0.0
    confidence: float | None = None
    compression: float = 0.0
    language: str | None = None
    first_text_at: float = 0.0
    last_text_at: float = 0.0
    stopped_at: float = 0.0
    levels: list[float] = field(default_factory=list)  # the caller's loudness (RMS) per audio frame while speaking
    ended_by_ai: bool = False  # TURN_COMPLETION=llm: ended on the brain's verdict before Smart Turn's fallback
    held: str = ""  # the agent waited for more after an unfinished-sounding turn: "timeout" (none came) | "continued"
    got_text: asyncio.Event = field(default_factory=asyncio.Event)

    @property
    def text(self) -> str:
        return " ".join(p for p in self.parts if p).strip()


def rms(pcm: bytes) -> float:
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(a * a))) if len(a) else 0.0


def dbfs(level: float) -> float | None:
    """An int16 RMS level in dB below full scale (0 = the loudest possible; quiet speech is about -45 or lower)."""
    return round(20 * float(np.log10(level / 32768)), 1) if level > 0 else None


def _metrics(result) -> tuple[float, float | None, float]:
    """no_speech, confidence, compression from a Whisper verbose result (Groq). Others: unknown."""
    segments = getattr(result, "segments", None) or (result.get("segments") if isinstance(result, dict) else None)
    if not segments:
        return 0.0, None, 0.0

    def get(s, k, d=0.0):
        return (s.get(k, d) if isinstance(s, dict) else getattr(s, k, d)) or d

    return (max(get(s, "no_speech_prob") for s in segments),
            sum(get(s, "avg_logprob") for s in segments) / len(segments),
            max(get(s, "compression_ratio") for s in segments))


class TurnTaker(FrameProcessor):
    def __init__(self, *, link, mixer, settings, vad_stop_secs: float = 0.2, tts_switch=None, barge_mode: str = "classify",
                 streaming_stt: bool = True, greeting: dict | None = None, session_id: str = "", **kwargs):
        super().__init__(**kwargs)
        self.brain, self.mixer, self.s = link, mixer, settings
        self.ai_turns = settings.turn_completion == "llm"  # the brain judges whether a sentence is finished
        if self.ai_turns and hasattr(link, "on_prepared"):
            link.on_prepared = self._on_prepared
        self.vad_stop_secs, self.tts_switch, self.barge_mode = vad_stop_secs, tts_switch, barge_mode
        self.smart_turn_info: dict | None = None  # set by pipeline.build (watch_turns): what Smart Turn decided
        self.streaming_stt, self.greeting, self.session_id = streaming_stt, greeting, session_id
        self.language = (greeting or {}).get("language", "hi")
        self._tts_language = None
        self.mode = "ai"  # ai | hold | human
        self.handoff: dict | None = None
        self.end_reason = ""
        self._turn: Turn | None = None
        self._bot_speaking = False
        self._bot_started_at = 0.0
        self._bot_idle = asyncio.Event()
        self._bot_idle.set()
        self._reply_task: asyncio.Task | None = None
        self._reply_turn_id = ""
        self._reply_audio = False  # has the current reply's audio started?
        self._reply_audio_at = 0.0
        self._agent_text = ""
        self._last_question = ""
        self._pending_prefix = ""  # an unfinished turn waiting for its rest
        self._prepared = ""  # words the brain is reading early (the turn is not over yet)
        self._pending_task: asyncio.Task | None = None
        self._no_input_task: asyncio.Task | None = None
        self._hold_task: asyncio.Task | None = None
        self._reprompts = 0
        self._unclear = 0
        self._awaiting_code = False
        self._dtmf = ""
        self._caller_levels: list[float] = []
        self._recent_levels: list[float] = []
        self._speech_end = 0.0  # when the caller last stopped speaking (VAD stop minus its own wait)
        self._in_speech = False
        self._tasks: set[asyncio.Task] = set()
        self._ended = False
        self.metrics: list[dict] = []  # per-reply timings (also sent to the brain and the page)
        self.log: list[dict] = []  # everything the page was told (the bench reads it)

    # ───────── helpers ─────────

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception():
            logger.opt(exception=task.exception()).error("turn-taker task failed")
            self.brain.event("error", source="voice", error=type(task.exception()).__name__)

    async def tell(self, event: dict) -> None:
        """A message to the page (data channel): transcripts, agent text, keypad, barge-in checks, metrics."""
        event = {"t": round(time.monotonic(), 3), **event}
        self.log.append(event)
        await self.push_frame(OutputTransportMessageUrgentFrame(message=event))

    @property
    def agent_active(self) -> bool:
        return (self._reply_task is not None and not self._reply_task.done()) or self._bot_speaking

    async def _speak(self, speech: str, language: str) -> None:
        if self.tts_switch and language != self._tts_language:
            frame = self.tts_switch(language)
            if frame is not None:
                await self.push_frame(frame)
            self._tts_language = language
        await self.push_frame(TTSSpeakFrame(speech))

    async def _wait_played(self, start_timeout: float = 8.0) -> None:
        """Until what was queued for the caller has been heard (or it never started)."""
        deadline = time.monotonic() + start_timeout
        while self._bot_idle.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.03)
        while True:
            await self._bot_idle.wait()
            await asyncio.sleep(0.3)  # a gap between two sentences is not the end
            if self._bot_idle.is_set():
                return

    # ───────── frames ─────────

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self.brain.caller_audio(frame.audio)  # for the recording, and the desk once a person takes the call
            level = rms(frame.audio)
            self._recent_levels = (self._recent_levels + [level])[-25:]
            if self._in_speech and not self._bot_speaking:
                self._caller_levels = (self._caller_levels + [level])[-500:]
            if self._in_speech and self._turn is not None and len(self._turn.levels) < 3000:
                self._turn.levels.append(level)
            return  # nothing after this processor needs the caller's audio
        if isinstance(frame, StartFrame):
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, VADUserStartedSpeakingFrame):
            self._in_speech = True
            self._prepare("")  # they go on: the early reading will not match
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            self._in_speech = False
            self._speech_end = time.monotonic() - self.vad_stop_secs
            if self._turn and not self._turn.parts and self.s.turn_mode != "sarvam_vad":
                self._spawn(self._noise_watch(self._turn))
        elif isinstance(frame, UserStartedSpeakingFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._user_started()
        elif isinstance(frame, UserStoppedSpeakingFrame) and direction == FrameDirection.DOWNSTREAM:
            if self._turn:
                self._turn.stopped_at = time.monotonic()
                if not self._turn.parts and self.s.turn_mode == "sarvam_vad":  # Sarvam's own end: its final follows
                    self._spawn(self._noise_watch(self._turn))
                self._spawn(self._decide(self._turn))
        elif isinstance(frame, InterimTranscriptionFrame):
            await self._interim(frame.text)
        elif isinstance(frame, TranscriptionFrame):
            self._transcript(frame)
            return  # consumed: the brain gets the whole turn, not the pieces
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._bot_speaking, self._bot_started_at = True, time.monotonic()
            self._bot_idle.clear()
            if self._reply_task and not self._reply_task.done() and not self._reply_audio:
                self._reply_audio, self._reply_audio_at = True, time.monotonic()
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self._bot_speaking = False
            self._bot_idle.set()
        elif isinstance(frame, InterruptionFrame) and self.barge_mode == "pipecat":
            await self._stop_reply("interrupted")  # Pipecat already stopped the audio; stop the brain's turn too
        elif isinstance(frame, InputTransportMessageFrame):
            await self._page_message(frame.message)
            return
        elif isinstance(frame, InputDTMFFrame):
            await self._dtmf_key(str(frame.button.value))
            return
        elif isinstance(frame, (EndFrame, CancelFrame)):
            await self._shutdown(frame)
        await self.push_frame(frame, direction)

    # ───────── the caller speaks ─────────

    async def _user_started(self) -> None:
        self._cancel(self._no_input_task)
        if self.mode != "ai":
            self._turn = None
            return
        if self._pending_task and not self._pending_task.done():  # the rest of an unfinished turn is coming
            self._pending_task.cancel()
        turn = Turn()
        self._turn = turn
        if self.agent_active and self.barge_mode == "classify":
            now = time.monotonic()
            grace = self._bot_speaking and now - self._bot_started_at < BARGE_GRACE_S
            if self._bot_speaking and not grace and self._quieter_than_caller():
                turn.ignored = "background"  # a TV or people nearby: much quieter than this caller
            else:
                # Speech in the first 0.3 s of agent audio used to be dropped as echo: it was often the rest of the
                # caller's own sentence (bench group B). Now its words decide (classify_barge -> echo).
                turn.barge, turn.grace = True, grace
                resumed = self._speech_end and now - self._speech_end < CONTINUE_MERGE_S
                turn.thinking_only = not self._reply_audio or bool(resumed)
                if self._bot_speaking:
                    self.mixer.duck(DUCK_GAIN)  # keep talking, quieter, while we check what this is
            await self.tell({"type": "speech_started", "barge_in": turn.barge, "ignored": turn.ignored or None})
        else:
            await self.tell({"type": "speech_started", "barge_in": False})

    def _quieter_than_caller(self) -> bool:
        if len(self._caller_levels) < 30:
            return False
        recent = sorted(self._recent_levels[-12:])
        caller = sorted(self._caller_levels)
        return recent[len(recent) // 2] < caller[len(caller) // 2] * BARGE_QUIET_RATIO

    async def _interim(self, text: str) -> None:
        turn = self._turn
        if not turn or not text:
            return
        turn.interim = text
        await self.tell({"type": "interim", "text": text})
        if turn.barge and not turn.interrupted and not turn.grace and self.agent_active:
            said = words(text)
            real = [w for w in said if w not in _BACKCHANNEL]
            if any(w in STOP_WORDS for w in said) or len(real) >= EARLY_INTERRUPT_WORDS:
                turn.interrupted = True  # a streaming STT tells us early: stop now, not at the end of the sentence
                await self._interrupt()

    async def _noise_watch(self, turn: Turn) -> None:
        """Pipecat keeps a turn open until it has words (up to its 5 s backstop). A cough or a door has none: if no
        words come within NOISE_WAIT_S of the sound stopping, the turn is dropped at once (and the agent, if it was
        ducked, is back at full volume) instead of after 5 s."""
        await asyncio.sleep(NOISE_WAIT_S)
        if self._turn is turn and not turn.parts and not self._in_speech:
            self._turn = None
            self.mixer.duck(1.0)
            await self.tell({"type": "speech_ignored", "reason": "noise"})
            self._dropped("noise", "", turn)
            if not self.agent_active:
                self._arm_no_input()

    def _transcript(self, frame: TranscriptionFrame) -> None:
        turn = self._turn or Turn()
        if self._turn is None:
            self._turn = turn
        text = (frame.text or "").strip()
        if text and turn.parts and text == turn.parts[-1]:
            text = ""  # the same final twice (seen after an interruption, bench D): "Nahi nahi ... Nahi nahi ..."
        if text:
            turn.parts.append(text)
            turn.first_text_at = turn.first_text_at or time.monotonic()
            turn.last_text_at = time.monotonic()
        turn.no_speech, turn.confidence, turn.compression = _metrics(frame.result)
        if frame.language:
            turn.language = str(frame.language)
        turn.got_text.set()
        if (turn is self._turn and not turn.stopped_at and not self._in_speech and self.mode == "ai"
                and not turn.barge and not turn.ignored and not self.agent_active and turn.text
                and not is_noise(turn.text, turn.no_speech)
                and not unclear_speech(turn.text, turn.no_speech, turn.confidence, turn.compression)):
            # the words are in but the turn is still held open (Smart Turn "not finished", or the silence timeout):
            # the brain reads them now, as _decide would send them
            self._prepare(" ".join(p for p in (self._pending_prefix, turn.text) if p).strip())

    def _dropped(self, reason: str, text: str, turn: Turn) -> None:
        """Speech that did not become a question, kept in the call record (call_events) so a missing sentence can be
        explained: noise | echo | backchannel | background | stop_word. The brain masks the words before saving."""
        detail = {"reason": reason, "heard": text[:200], "while_agent": turn.barge}
        if turn.levels:
            ordered = sorted(turn.levels)
            detail["speech_dbfs"] = dbfs(ordered[len(ordered) // 2])
        self.brain.event("speech_dropped", **detail)

    def _prepare(self, text: str) -> None:
        if text != self._prepared:
            self._prepared = text
            self.brain.prepare(text, judge=self.ai_turns)  # TURN_COMPLETION=llm (per call): ask whether it is finished

    async def _decide(self, turn: Turn) -> None:
        if not turn.parts:  # the transcript can arrive just after the turn ends (it is queued behind it)
            try:
                await asyncio.wait_for(turn.got_text.wait(), 2.0)
            except TimeoutError:
                pass
        await asyncio.sleep(0.05)  # let any later piece of the same transcript land
        if self._turn is turn:
            self._turn = None
        text = turn.text
        if turn.ignored:
            self.mixer.duck(1.0)
            await self.tell({"type": "speech_ignored", "reason": turn.ignored, "text": text})
            self._dropped(turn.ignored, text, turn)
            return
        if turn.barge and not turn.interrupted:
            verdict = classify_barge(text, turn.no_speech, self._agent_text)
            await self.tell({"type": "barge_in_check", "verdict": verdict, "text": text})
            if verdict in ("noise", "echo", "backchannel"):
                self._dropped(verdict, text, turn)
                self.mixer.duck(1.0)  # false alarm: back to normal volume (the agent never stopped)
                if not self.agent_active:
                    self._arm_no_input()
                return
            await self._interrupt()
        if is_noise(text, turn.no_speech):
            await self.tell({"type": "speech_ignored", "reason": "noise"})
            self._dropped("noise", text, turn)
            if not self.agent_active:
                self._arm_no_input()
            return
        if unclear_speech(text, turn.no_speech, turn.confidence, turn.compression):
            self._unclear += 1
            self.brain.event("unclear_speech", in_a_row=self._unclear)
            await self.tell({"type": "speech_ignored", "reason": "unclear", "in_a_row": self._unclear})
            self._reply_task = self._spawn(self._say_phrase("unclear_twice" if self._unclear >= 2 else "unclear"))
            return
        self._unclear = 0
        said = words(text)
        if turn.barge and not [w for w in said if w not in STOP_WORDS]:
            self._dropped("stop_word", text, turn)  # not lost: the agent stopped, as asked
            self._arm_no_input()  # just "stop" / "ruko": stay quiet and listen
            return
        merge = self._last_question if turn.barge and turn.thinking_only and not (said and said[0] in STOP_WORDS) else ""
        if self._pending_prefix:
            turn.held = "continued"  # the wait paid off: the caller went on
        text = " ".join(p for p in (self._pending_prefix, merge, text) if p).strip()
        self._pending_prefix = ""
        if self.s.incomplete_rule and not self.ai_turns and incomplete(text):
            waited = time.monotonic() - (self._speech_end or turn.stopped_at)
            self._pending_prefix = text  # if the caller goes on, the rest is added to this
            self._prepare(text)  # read now: if they say nothing more, this is the turn
            self._pending_task = self._spawn(self._finish_after(text, turn, max(0.0, self.s.incomplete_wait_ms / 1000 - waited)))
            await self.tell({"type": "waiting_for_more", "text": text})
            return
        self._start_reply(text, turn)

    async def _finish_after(self, text: str, turn: Turn, wait_s: float, final: bool = False) -> None:
        await asyncio.sleep(wait_s)
        if self._pending_prefix == text and self._turn is None:
            self._pending_prefix = ""
            turn.held = "timeout"  # waited and nothing more came: this wait was pure delay
            self._start_reply(text, turn, final=final)

    def _on_prepared(self, verdict: dict) -> None:
        """TURN_COMPLETION=llm: the brain read the words early and calls them a finished turn. If Smart Turn is still
        holding the turn open, end it now instead of waiting out its fallback. Only if nothing has changed since the
        words were sent: no new words, the caller not speaking, and the last words not just arrived (speech
        recognition can split one sentence into two finals)."""
        turn = self._turn
        if (not self.ai_turns or not verdict.get("complete") or turn is None or turn.stopped_at or self._in_speech
                or verdict.get("text") != self._prepared or not self._prepared or self.mode != "ai" or turn.barge
                or self.agent_active or time.monotonic() - turn.last_text_at < STABLE_TEXT_S):
            return
        turn.stopped_at = time.monotonic()
        turn.ended_by_ai = True
        self._spawn(self._decide(turn))

    # ───────── stopping the agent ─────────

    async def _interrupt(self) -> None:
        said = self._agent_text
        await self._stop_reply("interrupted")
        await self.broadcast_interruption()  # TTS stops, queued audio is dropped at the transport
        self.mixer.duck(1.0)
        self.brain.event("interrupted", while_saying=said[:200])
        await self.tell({"type": "interrupted"})

    async def _stop_reply(self, why: str) -> None:
        if self._reply_task and not self._reply_task.done():
            self._reply_task.cancel()
            if self._reply_turn_id:
                self.brain.cancel(self._reply_turn_id)
        self._agent_text = ""

    @staticmethod
    def _cancel(task: asyncio.Task | None) -> None:
        if task and not task.done():
            task.cancel()

    # ───────── replies ─────────

    def _start_reply(self, text: str, turn: Turn | None, input_kind: str = "speech", final: bool = False) -> None:
        if self._reply_task and not self._reply_task.done():
            self._reply_task.cancel()
            if self._reply_turn_id:
                self.brain.cancel(self._reply_turn_id)
        self._reprompts = 0
        self._prepared = ""  # the turn takes the early reading (or drops it)
        self._last_question = text
        self._reply_task = self._spawn(self._reply(text, turn, input_kind, final))

    async def _reply(self, question: str, turn: Turn | None, input_kind: str, final: bool = False) -> None:
        turn_id = uuid.uuid4().hex[:12]
        self._reply_turn_id, self._reply_audio, self._reply_audio_at = turn_id, False, 0.0
        self._awaiting_code = False
        decided = time.monotonic()
        speech_end = self._speech_end if input_kind == "speech" else decided
        timings = {"input": input_kind, "engine": "pipecat", "turn_mode": self.s.turn_mode}
        if self.ai_turns:
            timings["turn_completion"] = "llm"  # this call asks the brain whether the caller finished
        if turn and input_kind == "speech":
            timings.update(endpoint_ms=round((decided - speech_end) * 1000),
                           utterance_ms=round((turn.stopped_at - turn.started) * 1000) if turn.stopped_at else None)
            if turn.first_text_at:
                timings["stt_ms"] = max(0, round((turn.first_text_at - speech_end) * 1000))
            if turn.held:
                timings["held"] = turn.held
            # Where the end-of-speech wait went: Silero's stop wait, Smart Turn's verdict (and its fallback), the final
            # words from speech-to-text. All in ms from when the caller stopped speaking.
            timings["vad_stop_ms"] = round(self.vad_stop_secs * 1000)
            if turn.last_text_at:
                timings["stt_final_ms"] = max(0, round((turn.last_text_at - speech_end) * 1000))
            info = self.smart_turn_info
            if info and info.get("verdict_at", 0) >= turn.started:
                timings["smart_turn"] = info.get("verdict")
                if isinstance(info.get("prob"), (int, float)):
                    timings["smart_turn_prob"] = round(float(info["prob"]), 3)
                if isinstance(info.get("model_ms"), (int, float)):
                    timings["smart_turn_model_ms"] = round(float(info["model_ms"]))
                timings["smart_turn_at_ms"] = max(0, round((info["verdict_at"] - speech_end) * 1000))
                if info.get("fallback_at", 0) >= info["verdict_at"]:  # it said "not finished"; silence ended the turn
                    timings["smart_turn_fallback_ms"] = max(0, round((info["fallback_at"] - speech_end) * 1000))
            if final:
                timings["turn_final"] = True  # TURN_COMPLETION=llm: the wait is over; answer what was said
            if turn.ended_by_ai:
                timings["ended_by"] = "ai"  # the brain called it finished while Smart Turn still waited
            if turn.levels:  # how loud the caller was: tells "not heard" apart from "spoke too softly"
                ordered = sorted(turn.levels)
                timings["speech_dbfs"] = dbfs(ordered[len(ordered) // 2])
                timings["speech_peak_dbfs"] = dbfs(ordered[-1])
        await self.tell({"type": "user", "text": question, "stt_language": turn.language if turn else None})
        trace_id, sentences, unfinished = None, 0, False
        try:
            async for event in self.brain.turn(question, timings, turn_id):
                kind = event.get("kind")
                if kind == "incomplete":  # TURN_COMPLETION=llm: they stopped mid-sentence; nothing is said
                    unfinished = True
                elif kind == "understood":
                    self.language = event.get("language") or self.language
                elif kind == "auth":
                    self._awaiting_code = (event.get("auth") or {}).get("status") in CODE_PENDING
                    await self.tell({"type": "auth", **(event.get("auth") or {})})
                elif kind == "sentence":
                    sentences += 1
                    self._agent_text = event.get("text", "")
                    await self.tell({"type": "agent_text", "text": self._agent_text})
                    await self._speak(event.get("speech") or self._agent_text, event.get("language") or self.language)
                elif kind == "handoff":
                    self.handoff = event.get("handoff")
                elif kind == "done":
                    trace_id = event.get("trace_id")
                    await self.tell({"type": "reply_done", "outcome": event.get("outcome"), "trace_id": trace_id,
                                     "language": event.get("language"), "citations": event.get("citations", [])})
                elif kind == "error":
                    await self._say_phrase("unclear", wait=False)
            if sentences:
                await self._wait_played()
        except asyncio.CancelledError:
            # Interrupted (the caller cut in) or replaced: still record how fast the reply started, or interrupted turns
            # disappear from the speed numbers (call 734c0db0 turn 1 had no first audio).
            if trace_id and self._reply_audio_at and input_kind == "speech":
                ms = round((self._reply_audio_at - speech_end) * 1000)
                self.brain.voice_timings(trace_id, {**timings, "voice_to_voice_ms": ms, "first_audio_ms": ms,
                                                    "interrupted": True})
            raise
        except Exception as e:
            logger.error(f"reply failed: {type(e).__name__}")
            self.brain.event("error", source="reply", error=type(e).__name__)
            await self._say_phrase("unclear", wait=True)
        if unfinished and self._turn is None and not self._pending_prefix:
            # keep listening: more words join these (as with "...and"); else, after the usual wait, they are answered
            self._pending_prefix = question
            waited = time.monotonic() - speech_end
            self._pending_task = self._spawn(self._finish_after(
                question, turn or Turn(), max(0.0, self.s.incomplete_wait_ms / 1000 - waited), final=True))
            await self.tell({"type": "waiting_for_more", "text": question, "by": "ai"})
            return
        voice = {**timings}
        if self._reply_audio_at and input_kind == "speech":
            voice["voice_to_voice_ms"] = round((self._reply_audio_at - speech_end) * 1000)
            voice["first_audio_ms"] = voice["voice_to_voice_ms"]
        self.metrics.append(voice)
        await self.tell({"type": "turn_metrics", **voice})
        if trace_id:
            self.brain.voice_timings(trace_id, voice)
        self._agent_text = ""
        if self.handoff and self.mode == "ai":
            self._start_hold()
            return
        self._arm_no_input()

    async def _say_phrase(self, kind: str, wait: bool = True) -> None:
        try:
            p = await self.brain.phrase(kind, self.language)
        except Exception:
            return
        self._agent_text = p["text"]
        await self.tell({"type": "agent_text", "text": p["text"], "phrase": kind})
        self.brain.event("disclosure" if kind == "greeting" else "phrase", phrase=kind, text=p["text"])
        await self._speak(p["speech"], p.get("language") or self.language)
        if wait:
            await self._wait_played()
            await self.tell({"type": "phrase_played", "phrase": kind})
            self._agent_text = ""
            if kind not in ("goodbye",):
                self._arm_no_input()

    async def begin(self) -> None:
        """The caller is connected: the greeting (an AI assistant, the call may be recorded)."""
        if self.greeting:
            self._agent_text = self.greeting["text"]
            self.language = self.greeting.get("language", self.language)
            await self.tell({"type": "agent_text", "text": self.greeting["text"], "phrase": "greeting"})
            self.brain.event("disclosure", phrase="greeting", text=self.greeting["text"])

            async def greet():
                await self._speak(self.greeting["speech"], self.language)
                await self._wait_played()
                await self.tell({"type": "phrase_played", "phrase": "greeting"})  # the voice test speaks only after this
                self._agent_text = ""
                self._arm_no_input()

            self._reply_task = self._spawn(greet())
        else:
            self._arm_no_input()

    # ───────── silence ─────────

    def _arm_no_input(self) -> None:
        self._cancel(self._no_input_task)
        if not self._ended and self.mode == "ai":
            self._no_input_task = self._spawn(self._no_input())

    async def _no_input(self) -> None:
        code = self._awaiting_code
        await asyncio.sleep(self.s.code_wait_s if code else self.s.no_input_s)
        if self._turn is not None or self.agent_active or self.mode != "ai" or self._pending_prefix:
            return
        self._reprompts += 1
        if self._reprompts >= 2:
            await self._say_phrase("goodbye", wait=True)
            await self.end_call("no_input")
            return
        self._reply_task = self._spawn(self._say_phrase("code_reminder" if code else "reprompt"))

    # ───────── keypad, page messages ─────────

    async def _page_message(self, message) -> None:
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "otp":
            await self.submit_code(str(message.get("code", ""))[:8])
        elif kind == "text" and message.get("text") and self.mode == "ai":
            self._cancel(self._no_input_task)
            if self.agent_active:
                await self._interrupt()
            self._start_reply(str(message["text"])[:1000], None, "text")
        elif kind == "end":
            await self.end_call("caller hung up")

    async def _dtmf_key(self, key: str) -> None:
        if key == "#" or (key.isdigit() and len(self._dtmf) == 5):
            code = self._dtmf + (key if key.isdigit() else "")
            self._dtmf = ""
            await self.submit_code(code)
        elif key == "*":
            self._dtmf = ""
        elif key.isdigit():
            self._dtmf += key

    async def submit_code(self, code: str) -> None:
        """A keypad code: to the brain's check only. Never logged here, never to speech-to-text or the LLM."""
        if self.mode != "ai" or not code:
            return
        self._cancel(self._no_input_task)
        if self.agent_active:
            await self._interrupt()
        try:
            result = await self.brain.verify(code)
        except Exception:
            return
        auth = result.get("auth") or {}
        self._awaiting_code = auth.get("status") in CODE_PENDING
        self.language = result.get("language") or self.language
        await self.tell({"type": "auth", **auth})
        pending = result.get("pending_question")

        async def say_then_resume():
            self._agent_text = result.get("text", "")
            await self.tell({"type": "agent_text", "text": self._agent_text})
            await self._speak(result.get("speech") or self._agent_text, self.language)
            if pending:  # queued right behind "you are verified": no gap
                self._start_reply(pending, None, "after_verification")
                return
            await self._wait_played()
            self._agent_text = ""
            self._arm_no_input()

        self._reply_task = self._spawn(say_then_resume())

    # ───────── transfer to a person ─────────

    def _start_hold(self) -> None:
        self.mode = "hold"
        self._cancel(self._no_input_task)
        self._turn = None
        self.mixer.set_hold(True)
        self.brain.event("on_hold", handoff=(self.handoff or {}).get("id"), department=(self.handoff or {}).get("department"))
        self._hold_task = self._spawn(self._hold())
        self._spawn(self.tell({"type": "handoff", "status": "waiting", **(self.handoff or {})}))

    async def _hold(self) -> None:
        started, next_message = time.monotonic(), time.monotonic() + HOLD_MESSAGE_S
        while self.mode == "hold":
            if time.monotonic() - started > self.s.handoff_wait_s:
                try:
                    result = await self.brain.handoff_timeout((self.handoff or {}).get("id", ""), self.language)
                except Exception:
                    result = {}
                self.mode = "ai"
                self.mixer.set_hold(False)
                if result.get("text"):
                    await self.tell({"type": "agent_text", "text": result["text"]})
                    await self._speak(result.get("speech") or result["text"], self.language)
                    await self._wait_played()
                await self.end_call("nobody available: callback booked")
                return
            if time.monotonic() >= next_message:
                next_message = time.monotonic() + HOLD_MESSAGE_S
                await self._say_phrase("hold", wait=False)
            await asyncio.sleep(0.25)

    async def agent_joined(self, event: dict) -> None:
        """A person accepted at the desk: music off, and from now on the caller and the person talk directly."""
        self.mode = "human"
        self._cancel(self._hold_task)
        self.mixer.set_hold(False)
        if self.agent_active:
            await self._stop_reply("agent joined")
            await self.broadcast_interruption()
        await self.tell({"type": "handoff", "status": "active", "agent": event.get("agent"), **(self.handoff or {})})

    # ───────── the end ─────────

    async def end_call(self, reason: str) -> None:
        if self._ended:
            return
        self._ended, self.end_reason = True, reason
        await self.tell({"type": "end", "reason": reason})
        await self.push_frame(EndWorkerFrame(reason=reason))

    async def _shutdown(self, frame: Frame) -> None:
        self._ended = True
        for task in list(self._tasks):
            if task is not asyncio.current_task():
                task.cancel()
        reason = {"no_input": "no_input"}.get(self.end_reason, self.end_reason or "caller hung up")
        await self.brain.close(reason)
