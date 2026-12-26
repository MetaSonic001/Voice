"""The conversation core: one caller turn in, a checked reply out. Channel-agnostic: REST and voice both use it.

Per turn:
  1. a keypad code typed as text is checked and never stored (`_code_turn`)
  2. mask       account, card and phone numbers, codes and IDs leave the text before anything else sees it
  3. a reply to a question of ours that code can be certain of ("yes", "no", "6712") is acted on in code, no LLM call
  4. small talk and injection attempts are answered in code, no LLM call (`_in_code`)
  5. everything else goes to the agent: one streamed LLM call, code-owned policy, slots and checks (agent/turn.py)
  6. the call's open requests are offered next ("Shall I go on to ...?", services/agenda.py)
  7. the turn is recorded: trace, audit, metrics

`turn()` yields events as soon as they are ready (voice speaks each checked sentence immediately); `ask()` collects the
same events into one Reply (REST).
"""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict

from app.adapters.http_bank import BANK_CALLS
from app.adapters.llm import LLMError
from app.agent import policy
from app.agent.turn import Agent, TurnInput
from app.logs import log
from app.logs import trace_id as trace_ctx
from app.ports import LLM
from app.services import agenda, open_questions
from app.services.audit import AuditStore, grounding, log_turn
from app.services.auth import AuthService
from app.services.confirm import plain_yes, read_reply
from app.services.content import Table, current, for_session, phrase, release_of, track, tracked, use
from app.services.guard import injection
from app.services.journeys import Journeys, Step, expired
from app.services.journeys import pending as make_pending
from app.services.language import reply_language
from app.services.numbers import speech_text
from app.services.personal import fill
from app.services.privacy import is_code_entry, redact
from app.services.retrieval import Retriever, _ms
from app.services.setups import setup_of
from app.services.smalltalk import REPLIES as SMALLTALK
from app.services.smalltalk import is_fragment, is_goodbye, is_repeat, reply_for
from app.services.state import CallState, StateStore
from app.services.store import TraceStore
from app.services.turns import Reply, TurnEvent

logger = logging.getLogger(__name__)
PROMPT_VERSION = "2026-12-26.1"  # recorded on every turn; each turn also keeps its system message's fingerprint

TEMPLATES = Table("core")  # fixed sentences: brain/content/catalog.json, "core.*"
AUTH_TEMPLATE = {"otp_sent": "otp_sent", "need_mobile": "need_mobile", "not_registered": "not_registered",
                 "locked": "locked", "too_many_codes": "locked", "verified": "verified", "invalid": "otp_invalid",
                 "expired": "otp_expired", "no_code": "no_code", "already_verified": "already_verified",
                 "unavailable": "unavailable"}  # the bank didn't answer: the code stays valid
_MOBILE = re.compile(r"(?:\+?91[\s-]?|0)?([6-9](?:[\s-]?\d){9})(?!\d)")
# Outcomes that end in a question to the caller or a hand-over: what else they asked is offered later
HOLDING = {"clarify", "confirm", "auth_required", "handoff", "refused", "error", "action_failed"}
EARLY_KEEP_S = 30.0  # an early search nobody asked for is dropped after this


async def _ready(value):
    """An already-known value, awaitable like the database read it stands in for."""
    return value


def template(kind: str, language: str, **values) -> str:
    return fill(TEMPLATES, kind, language, **values)


_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_DIGIT_NAMES = {w: str(d) for d, words in enumerate([
    "zero oh shunya शून्य", "one ek एक", "two do दो", "three teen तीन", "four char chaar चार",
    "five paanch panch पांच पाँच", "six chhe chhah छह छः", "seven saat सात", "eight aath आठ", "nine nau नौ"])
    for w in words.split()}
_DIGIT_NAME = re.compile(r"(?<![\wऀ-ॿ])(" + "|".join(sorted(_DIGIT_NAMES, key=len, reverse=True)) + r")(?![\wऀ-ॿ])", re.I)


def spoken_digits(text: str) -> str:
    """'saat ek shunya ...' / 'seven one zero ...' -> '7 1 0 ...' (for reading a mobile number said aloud)."""
    return _DIGIT_NAME.sub(lambda m: _DIGIT_NAMES[m.group(1).lower()], text)


def auth_payload(result) -> dict:
    """What a client needs to show for an auth step. The simulated SMS exists only with OTP_DELIVERY=simulated."""
    out = {"status": result.status, "masked_mobile": result.masked_mobile or None}
    if result.status == "invalid":
        out["attempts_left"] = result.attempts_left
    if result.simulated_sms:
        out["simulated_sms"] = result.simulated_sms
    if result.status == "verified" and result.customer:
        out["name"] = result.customer.name
    return out


def auth_message(result, language: str, why_said: bool = False) -> str:
    """What the caller hears for an auth step (otp_sent, invalid, locked...). `why_said`: the reason for verifying
    was already given (auth_ack), so only the code part follows."""
    kind = AUTH_TEMPLATE.get(result.status, "locked")
    if kind == "otp_sent":
        return template("otp_code" if why_said else kind, language, last4=result.masked_mobile[-4:])
    if kind == "otp_invalid":
        return template(kind, language, left=result.attempts_left, tries="try" if result.attempts_left == 1 else "tries")
    return template(kind, language)


class Conversation:
    def __init__(self, llm: LLM, retriever: Retriever, traces: TraceStore, settings, auth: AuthService | None = None,
                 audit: AuditStore | None = None, journeys: Journeys | None = None):
        self.llm, self.retriever, self.traces, self.s, self.auth, self.audit = llm, retriever, traces, settings, auth, audit
        self.journeys = journeys
        self.agent = Agent(llm, retriever, settings, auth, journeys, traces, auth_step=self._auth_step,
                           settle_step=self._settle_step)
        self.states = StateStore(traces.db)
        self.setup_id, self.setup = setup_of(settings, PROMPT_VERSION)  # recorded on every turn (grouped by setup)
        self.summariser = None  # set by the container; writes the AI handover summary in the background
        self.releases = None  # set by the container: keeps a call on its release across brain copies
        self.masker = None  # set by the container when PII_GUARD=true (adapters/pii_model.py); else our rules alone
        self._prepared: dict[str, tuple[str, object, asyncio.Task | None, float]] = {}  # session: (words, search, mask, at)
        self._background: set[asyncio.Task] = set()

    async def ask(self, question: str, session_id: str | None = None, extra_timings: dict | None = None) -> Reply:
        reply = None
        async for event in self.turn(question, session_id, extra_timings):
            if event.kind == "done":
                reply = event.reply
        return reply

    async def prepare(self, question: str, session_id: str) -> None:
        """Voice calls, while the engine waits to be sure the caller has finished: start the early search and the PII
        check on the words so far. The turn adopts both if its words are the same (`_take_prepared`), so neither waits
        after the caller has finished. Read-only: nothing is saved or said, no LLM call; the words stay in this process.
        Empty text = drop it (the caller spoke again)."""
        self._drop_prepared(session_id)
        raw = question.strip()
        if not session_id or not raw or is_code_entry(raw) or injection(raw):
            return
        search = self.agent.early_search(raw, None)
        mask = (asyncio.create_task(asyncio.to_thread(self.masker.mask, raw, True)) if self.masker else None)
        if mask is not None:
            mask.add_done_callback(lambda t: t.cancelled() or t.exception())
        self._prepared[session_id] = (raw, search, mask, time.monotonic())

    def _take_prepared(self, session_id: str | None, raw: str, timings: dict, speech: bool):
        """(early search, PII task) for this turn: the ones prepared for these exact words, else a fresh search."""
        found = self._prepared.pop(session_id, None) if session_id else None
        if found is not None:
            words, search, mask, at = found
            if words == raw and time.monotonic() - at <= EARLY_KEEP_S:
                if search is not None:
                    search.adopt(timings)
                timings["prepared"] = True
                return search, (mask if speech else None)
            if search is not None:
                search.cancel()
            if mask is not None:
                mask.cancel()
        return self.agent.early_search(raw, timings), None

    def _drop_prepared(self, session_id: str | None) -> None:
        now = time.monotonic()
        for sid, (_, search, mask, at) in list(self._prepared.items()):
            if sid == session_id or now - at > EARLY_KEEP_S:
                self._prepared.pop(sid, None)
                for task in (search, mask):
                    if task is not None:
                        task.cancel()

    async def turn(self, question: str, session_id: str | None = None,
                   extra_timings: dict | None = None) -> AsyncIterator[TurnEvent]:
        """Run one turn, yielding events as they become available. Always ends with a `done` event.
        Also times the first sentence of the reply on every path (`first_reply_ms`, the brain's time to first output),
        shown on each call's Speed & cost tab."""
        use(for_session(session_id))  # the catalogue release this call is on (a canary or the main one), for the whole turn
        track()  # which sentences this turn uses, for the trace
        started = time.perf_counter()
        timings: dict = dict(extra_timings or {})
        inner = self._turn(question, session_id, timings, started)
        try:
            async for event in inner:
                if event.kind == "sentence" and "first_reply_ms" not in timings:
                    timings["first_reply_ms"] = _ms(started)  # the same dict the trace is saved from
                yield event
        finally:
            await inner.aclose()  # a barge-in closes this generator: the inner one records the interrupted turn

    async def _turn(self, question: str, session_id: str | None, timings: dict, started: float) -> AsyncIterator[TurnEvent]:
        tid = str(uuid.uuid4())
        trace_ctx.set(tid)
        data: dict = {"setup_id": self.setup_id, "setup": self.setup, "prompt_version": PROMPT_VERSION,
                      "content": release_of(current()), "models": {
            "agent": self.agent.model, "embedder": self.retriever.embedder.name, "reranker": self.retriever.reranker.name}}
        raw = question.strip()
        bank_calls: list = []  # every bank system call made for this turn (evidence on /calls)
        calls_token = BANK_CALLS.set(bank_calls)
        if session_id and self.auth and is_code_entry(raw) and await asyncio.to_thread(self.auth.awaiting_code, session_id):
            async for event in self._code_turn(tid, raw, session_id, timings, started):
                yield event
            return
        # The early search was started during the end-of-turn wait (prepare) for these same words,
        # or starts now, beside the PII check below; never after the LLM (agent/search.py)
        early, premasked = self._take_prepared(session_id, raw, timings, timings.get("input") == "speech")
        question = redact(raw)
        reply: Reply | None = None
        lang, intent = "en", "unknown"
        history: list = []
        channel = "call" if timings.get("input") in ("speech", "text", "after_verification") else "chat"
        state = CallState()
        try:
            loaded = asyncio.to_thread(lambda: (
                self.traces.history(session_id, self.s.history_turns), self.traces.pending(session_id),
                self.states.load(session_id))) if session_id else _ready(([], None, state))
            # The verified caller's details are read at the same time, not after. Never for "thanks" or "umm": nothing is
            # read that the turn doesn't need. All three finish before anything is decided or changed.
            caller = self.agent.read_caller(session_id) if not policy.answered_in_code(raw) else _ready(None)
            # The request that waited for the keypad code was masked when it was asked. Masking the masked words again turned
            # [NAME_1] into [ADDRESS_1] (office D6, 24 Dec).
            masked_before = str(timings.get("input", "")).startswith("after_verification")
            if self.masker and not masked_before:  # the PII model runs while the call's history loads, so it adds only what it takes beyond that
                t = time.perf_counter()
                question, (history, waiting, state), caller = await asyncio.gather(
                    premasked or asyncio.to_thread(self.masker.mask, raw, timings.get("input") == "speech"), loaded, caller)
                timings["pii_ms"] = _ms(t)
            else:
                (history, waiting, state), caller = await asyncio.gather(loaded, caller)
            if self.releases and session_id:
                again = await asyncio.to_thread(self.releases.restore, session_id, state.release)
                if again is not None:
                    use(again)
                    data["content"] = release_of(again)
            state_before = asdict(state)
            if not current().preview:  # saved with the state, so another brain copy keeps this call on it
                state.release = current().release
            # The agent asked something ("Shall I block card ending 6712?"): a plain yes / no / choice is read in code,
            # with no LLM call. Any other reply goes to the agent with the question it leaves or answers (`left`).
            step, left, go_on = None, None, ""
            if waiting and self.journeys:
                lang = waiting.get("lang", "en")
                if waiting.get("kind") == "agenda_next":  # "Shall I go on to X?": a plain yes / no is read in code
                    said = read_reply(raw)
                    if not expired(waiting) and (said in ("yes", "no") or is_goodbye(raw)):
                        go_on = "yes" if said == "yes" and not is_goodbye(raw) else "no"
                elif not expired(waiting) and await asyncio.to_thread(self._model_reads, session_id, waiting, raw, question):
                    data["reply_read_by"] = "model"
                elif not expired(waiting):
                    step = await asyncio.to_thread(self.journeys.resolve, session_id, waiting, raw, lang, channel)
                if step is None:
                    left = None if go_on else waiting
                    await asyncio.to_thread(self.traces.set_pending, session_id, None)
            asked = question  # what the agent is asked: the caller's words, or the open request they just said yes to
            if go_on == "yes":
                item = agenda.find(state, waiting.get("item"))
                if item is None or item["status"] != agenda.OPEN:
                    go_on = "no"  # already answered elsewhere: nothing left
                else:
                    item["status"], go_on = "done", ""
                    asked = data["open_request"] = item["quote"]
                    if early is not None:
                        early.cancel()
                    early = self.agent.early_search(asked, timings)
            # Asked for the registered mobile number: read it from the caller's own words (before redaction),
            # in code - it never goes to the LLM.
            mobile = _MOBILE.search(spoken_digits(raw.translate(_DEVANAGARI_DIGITS)))
            if go_on:
                agenda.stop(state)
                data["goodbye"] = is_goodbye(raw)
                text = (reply_for(raw, lang) if data["goodbye"] else "") or agenda.say("stopped", lang)
                intent = "smalltalk"
                async for event in self._say(tid, session_id, intent, lang, text, "answered"):
                    if event.kind == "done":
                        reply = event.reply
                    else:
                        yield event
            elif step is not None:
                intent = "confirmation"
                customer = await asyncio.to_thread(self.auth.verified_customer, session_id) if self.auth else None
                async for event in self._emit_step(tid, session_id, step, lang, intent, data, customer):
                    if event.kind == "done":
                        reply = event.reply
                    else:
                        yield event
                if step.outcome == "cancelled":
                    state.mark(str((waiting or {}).get("kind")), declined=True)
                elif step.outcome not in ("confirm", "clarify"):
                    state.mark(str((waiting or {}).get("kind")))
            elif mobile and self.auth and await asyncio.to_thread(self.auth.awaiting_mobile, session_id):
                lang, intent = (history[-1]["language"] if history else "en") or "en", "personal"
                result = await asyncio.to_thread(self.auth.submit_mobile, session_id, re.sub(r"\D", "", mobile.group(1)))
                async for event in self._auth_step(tid, session_id, result, lang, intent):
                    if event.kind == "done":
                        reply = event.reply
                    else:
                        yield event
            elif (self.auth and waiting is None and session_id and plain_yes(raw)
                  and await asyncio.to_thread(self.auth.awaiting_code, session_id)):
                # "हाँ" while the keypad code is awaited: said at once, no LLM call (call 32864366: silence for 2 s, twice)
                lang, intent = (history[-1].get("language") if history else None) or "en", "personal"
                text = phrase("core.otp_waiting", lang)
                yield TurnEvent("sentence", lang, intent, text, speech_text(text, lang))
                reply = Reply(tid, session_id, "auth_required", intent, lang, text, speech_text(text, lang), route="verify")
            else:
                cut_off = await asyncio.to_thread(self._cut_off, session_id, question) if session_id else []
                async for event in self._new_request(TurnInput(tid, session_id, raw if asked is question else asked, asked,
                                                               history, state, timings, data, early, left, cut_off, caller)):
                    if event.kind == "understood":
                        lang, intent = event.language, event.intent
                    if event.kind == "done":
                        reply = event.reply
                    else:
                        yield event
            if session_id and reply is not None and state.agenda:
                async for event in self._offer_next(session_id, state, reply, data):
                    yield event
                data["agenda"] = [{"id": i["id"], "label": agenda.label(i, "en"), "status": i["status"]} for i in state.agenda]
            if session_id and asdict(state) != state_before:
                await asyncio.to_thread(self.states.save, session_id, state)
        except (asyncio.CancelledError, GeneratorExit):
            # caller interrupted (voice barge-in): keep an audit record of what was asked and how far we got
            timings["total_ms"] = _ms(started)
            data.update(timings=timings, outcome="interrupted", grounding={"level": "n/a", "basis": ["caller interrupted"]})
            trace = {"id": tid, "session_id": session_id, "question": question, "language": lang,
                     "intent": intent, "outcome": "interrupted", "answer": "", "total_ms": timings["total_ms"], "data": data}
            log_turn(session_id, tid, question, "", intent, "interrupted", None, self.traces.save(trace))
            raise
        except Exception as e:
            logger.exception("turn failed")
            data["error"] = f"{type(e).__name__}: {e}"
            if intent == "unknown":  # the turn never finished: the call's language, or the script the caller used
                lang = (history[-1].get("language") if history else None) or reply_language(raw, None, lang)
            text = template("unavailable", lang)  # a system problem, said plainly - not "no information"
            yield TurnEvent("sentence", lang, intent, text, speech_text(text, lang))
            reply = Reply(tid, session_id, "error", intent, lang, text, speech_text(text, lang), route="handoff",
                          reason="internal_error")
            # The reply offers "our team": a real question, so "yes" transfers in code with no LLM call. Before, the
            # yes went to the LLM too and failed the same way (live call f4d36d3a, LLM rate limit).
            if session_id and self.journeys:
                try:
                    offer = self.journeys.offer_transfer("general", lang, "the agent could not answer (system error)")
                    await asyncio.to_thread(self.traces.set_pending, session_id, offer.pending)
                except Exception:  # noqa: BLE001 - the error reply is said either way
                    logger.warning("could not record the transfer offer", exc_info=True)
        timings["total_ms"] = _ms(started)
        reply.timings = timings
        data.update(timings=timings, outcome=reply.outcome, reason=reply.reason, route=reply.route,
                    citations=reply.citations, bank_calls=list(bank_calls))
        try:
            BANK_CALLS.reset(calls_token)
        except ValueError:  # reset from another context (a generator closed elsewhere): the next turn sets its own list
            pass
        if len(reply.answer.split()) > 80 and "?" not in reply.answer:  # style rule 1: flagged for review, never cut
            data["long_reply"] = len(reply.answer.split())
        data["grounding"] = grounding(reply.outcome, reply.intent, data, reply.citations, timings)
        trace = {"id": tid, "session_id": session_id, "question": question, "language": reply.language,
                 "intent": reply.intent, "outcome": reply.outcome, "answer": reply.answer,
                 "total_ms": timings["total_ms"], "data": data}
        await asyncio.to_thread(self._record, trace)
        log(logger, "turn", outcome=reply.outcome, intent=reply.intent, language=reply.language, reason=reply.reason,
            grounding=data["grounding"]["level"], total_ms=timings["total_ms"])
        yield TurnEvent("done", reply.language, reply.intent, reply=reply)

    # ───────── one turn's reply ─────────

    def _cut_off(self, session_id: str, question: str) -> list[str]:
        """Questions the caller talked over, less those these words already repeat (the voice engine joins a sentence that
        went on after a pause, so the new words often start with the old ones)."""
        now = " ".join(re.findall(r"\w+", question.lower()))
        return [q for q in self.traces.cut_off(session_id) if (old := " ".join(re.findall(r"\w+", q.lower()))) and old not in now]

    def _model_reads(self, session_id: str, waiting: dict, raw: str, question: str) -> bool:
        """A reply that code can't be certain of goes to the agent's one LLM call, whatever the open question is about
        (ADR 0006, 0007). Plain answers and small talk stay in code. The model's reading never changes a card."""
        return bool(open_questions.department(waiting) in policy.enabled(self.s)
                    and not policy.answered_in_code(question)
                    and not open_questions.certain(waiting, raw, lambda: self.auth.verified_customer(session_id)))

    async def _new_request(self, t: TurnInput) -> AsyncIterator[TurnEvent]:
        """A new request, or a reply only the model can read: the agent takes it, unless code answers it."""
        try:
            if why := policy.answered_in_code(t.question):
                async for event in self._in_code(t, why):
                    if event.kind == "done":
                        for text in await self.agent.ask_again(t.session_id, t.state, event.reply, t.raw):
                            spoken = speech_text(text, event.reply.language)  # an open question is kept
                            yield TurnEvent("sentence", event.reply.language, event.reply.intent, text, spoken)
                            event.reply.answer = f"{event.reply.answer} {text}".strip()
                            event.reply.speech_text = f"{event.reply.speech_text} {spoken}".strip()
                            t.data["vaani_resumed"] = "asked again"
                    yield event
                return
            said = False
            try:
                async for event in self.agent.turn(t):
                    said = said or event.kind in ("sentence", "auth")
                    yield event
            except LLMError:
                # The model is down and the caller was answering a question of ours: code reads the reply as far as it
                # can (services/journeys.resolve). Anything else is the usual "please try again".
                lang = (t.left or {}).get("lang", "en")
                step = await asyncio.to_thread(self.journeys.resolve, t.session_id, t.left, t.raw, lang, t.channel) \
                    if open_questions.readable(t.left) and not said and self.journeys else None
                if step is None:
                    raise
                t.data["read_by_code"] = "llm unavailable"
                async for event in self._emit_step(t.tid, t.session_id, step, lang, "confirmation", t.data):
                    yield event
        finally:
            if t.early is not None:
                t.early.cancel()

    async def _in_code(self, t: TurnInput, why: str) -> AsyncIterator[TurnEvent]:
        """Small talk ("thanks", "umm", "bye", "say that again") and injection attempts: a short reply, no LLM call."""
        self.agent.leave(t)  # "umm" at an open question: the question is kept
        tid, session_id, state, data = t.tid, t.session_id, t.state, t.data
        chosen = "en"  # the language picked when the call started, for a first turn that is only "hey" / "हाँ"
        if not t.history and session_id:
            chosen = ((await asyncio.to_thread(self.traces.session, session_id)) or {}).get("language") or "en"
        lang = (t.history[-1]["language"] if t.history else None) or reply_language(t.raw, None, chosen)
        if why == "injection":  # caught in code: it cannot be talked out of it
            data["safety_trigger"] = {"injection": True}
            logger.warning("security: manipulation attempt", extra={"data": {"trace_id": tid}})
            lang = reply_language(t.raw, None, "en")
            yield TurnEvent("understood", lang, "manipulation")
            async for event in self._say(tid, session_id, "manipulation", lang, template("manipulation", lang), "out_of_scope"):
                yield event
            return
        yield TurnEvent("understood", lang, "smalltalk")
        if is_fragment(t.question):  # "so, you know," is not a turn: say nothing and keep listening
            data["fragment"] = True
            yield TurnEvent("done", lang, "smalltalk", reply=Reply(tid, session_id, "smalltalk", "smalltalk", lang, "", ""))
            return
        if is_repeat(t.question):
            data["repeat"] = True
            last = await asyncio.to_thread(self.traces.last_answer, session_id) if session_id else ""
            text = last or phrase("journey.go_on", lang)  # nothing said yet: "please go on"
            async for event in self._say(tid, session_id, "smalltalk", lang, text, "answered" if last else "clarify"):
                yield event
            return
        data["courtesy"] = True
        if is_goodbye(t.raw):
            data["goodbye"] = True  # no "Shall I go on?" after a goodbye
            item = None if state.agenda_meta.get("bye_reminded") else agenda.next_offer(state)
            if item is not None and session_id and self.journeys:  # "Before you go, you'd also asked about X." (once)
                state.agenda_meta["bye_reminded"] = True
                text = agenda.offer_text(state, item, lang, bye=True)
                await asyncio.to_thread(self.traces.set_pending, session_id, make_pending(
                    "agenda_next", lang, **agenda.offer_pending(item, text)))
                async for event in self._say(tid, session_id, "smalltalk", lang, text, "answered"):
                    yield event
                return
        async for event in self._smalltalk(tid, session_id, t.raw, lang, state):
            yield event

    async def _offer_next(self, session_id: str, state: CallState, reply: Reply, data: dict) -> AsyncIterator[TurnEvent]:
        """End of a turn: hand open items to a person who is taking the call, or offer the next one ("Shall I go on to
        X?" / "Shall I go back to X?"). Never when the reply already ends in a question, a code request or a goodbye."""
        if reply.handoff or reply.outcome == "handoff":
            agenda.hand_over(state)
            return
        if (not reply.answer or reply.outcome in HOLDING or data.get("goodbye") or not self.journeys
                or await asyncio.to_thread(self.traces.pending, session_id)):
            return
        item = agenda.next_offer(state)
        if item is None:
            return
        lang = reply.language
        text = agenda.offer_text(state, item, lang)
        await asyncio.to_thread(self.traces.set_pending, session_id, make_pending(
            "agenda_next", lang, **agenda.offer_pending(item, text)))
        data["agenda_offer"] = item["id"]
        yield TurnEvent("sentence", lang, reply.intent, text, speech_text(text, lang))
        reply.answer = f"{reply.answer} {text}".strip()
        reply.speech_text = speech_text(reply.answer, lang)

    async def _code_turn(self, tid, raw: str, session_id: str, timings: dict, started: float) -> AsyncIterator[TurnEvent]:
        """Six digits arrived as a chat message while a code is pending. The code never reaches the LLM, the history
        or the logs: the turn is stored as "[code]". Typed text stands in for the keypad; digits that came through
        speech recognition are NOT accepted (the caller is asked to use the keypad)."""
        lang = await asyncio.to_thread(self.traces.last_language, session_id) or "en"
        by_voice = timings.get("input") == "speech"
        pending_question = None
        if by_voice:
            text, outcome, payload = template("code_by_keypad", lang), "auth_required", None
        else:
            payload, text, lang = await self.verify(session_id, raw)
            pending_question = payload.pop("pending_question", None) if payload.get("status") == "verified" else None
            outcome = "auth_required" if payload["status"] in ("otp_sent", "invalid") else (
                "answered" if payload["status"] == "verified" else "handoff")
        if payload:
            yield TurnEvent("auth", lang, "personal", auth=payload)
        yield TurnEvent("sentence", lang, "personal", text, speech_text(text, lang))
        timings["total_ms"] = _ms(started)
        data = {"prompt_version": PROMPT_VERSION, "content": release_of(current()), "timings": timings, "outcome": outcome, "code_entry": True,
                "grounding": {"level": "n/a", "basis": ["verification code (never stored)"]}}
        trace = {"id": tid, "session_id": session_id, "question": "[code]", "language": lang, "intent": "personal",
                 "outcome": outcome, "answer": text, "total_ms": timings["total_ms"], "data": data}
        await asyncio.to_thread(self._record, trace)
        reply = Reply(tid, session_id, outcome, "personal", lang, text, speech_text(text, lang),
                      route="verify" if outcome == "auth_required" else None, auth=payload)
        if pending_question:  # verified: now answer what the caller asked before the code was needed
            async for event in self.turn(pending_question, session_id, {"input": "after_verification"}):
                yield event
            return
        yield TurnEvent("done", lang, "personal", reply=reply)

    def _record(self, trace: dict) -> None:
        """Save the turn (hash-chained), write the transcript log lines and raise any alerts. Runs in a thread
        after the last sentence was produced, so it adds nothing to the caller's wait."""
        trace["data"].setdefault("phrases", tracked())
        digest = self.traces.save(trace)
        fields = (trace["data"].get("personal") or {}).get("fields") if trace["outcome"] == "answered" else None
        data = trace["data"]
        if fields is None and (data.get("contains_customer_data") or data.get("journey") or data.get("vaani_resumed") or (
                trace["intent"] in ("personal", "action", "issue", "fraud", "confirmation") and trace["outcome"] != "refused")):
            fields = [trace["outcome"]]  # account activity: the log says what happened, never the amounts or names
        log_turn(trace["session_id"], trace["id"], trace["question"], trace["answer"], trace["intent"],
                 trace["outcome"], fields, digest)
        if self.audit:
            try:
                self.audit.after_turn(trace["session_id"], trace, trace["data"]["grounding"]["level"])
            except Exception:  # an alert problem must never break the conversation
                logger.exception("alert check failed")

    async def _smalltalk(self, tid, session_id, question, lang, state: CallState) -> AsyncIterator[TurnEvent]:
        """A short line that fits what was said. The full greeting is said once per call (the voice line already played it)."""
        text = reply_for(question, lang)
        if not text:
            disclosed = bool(session_id) and await asyncio.to_thread(self.traces.has_event, session_id, "disclosure")
            if state.greeted or disclosed:
                text = SMALLTALK["hello_again"].get(lang, SMALLTALK["hello_again"]["en"])
            else:
                text = template("smalltalk", lang)
            state.greeted = True
        yield TurnEvent("sentence", lang, "smalltalk", text, speech_text(text, lang))
        yield TurnEvent("done", lang, "smalltalk", reply=Reply(tid, session_id, "smalltalk", "smalltalk", lang, text, speech_text(text, lang)))

    async def _settle_step(self, session_id, step: Step, intent, data, customer=None) -> None:
        """A bank step's bookkeeping: the question now open, account data read (audit), what
        the agent's next turn may see of it, and the summary a colleague reads before picking up."""
        if session_id:
            await asyncio.to_thread(self.traces.set_pending, session_id, step.pending)
        if step.fields and customer and self.auth:
            await asyncio.to_thread(self.auth.record_read, session_id, customer, intent, step.fields)
        data["said_masked"] = open_questions.model_view(step)  # no digits, nothing from the records (store.history)
        if step.handoff and self.summariser and session_id:
            task = asyncio.create_task(self.summariser.summarise(session_id, step.handoff["id"]))
            self._background.add(task)
            task.add_done_callback(self._background.discard)

    async def _emit_step(self, tid, session_id, step: Step, lang, intent, data, customer=None) -> AsyncIterator[TurnEvent]:
        """Say a journey step, remember any question now waiting, and record what happened."""
        await self._settle_step(session_id, step, intent, data, customer)
        data["journey"] = dict(step.data) | ({"waiting_for": step.pending["kind"]} if step.pending else {})
        for sentence in step.sentences:
            yield TurnEvent("sentence", lang, intent, sentence, speech_text(sentence, lang))
        if step.handoff:
            yield TurnEvent("handoff", lang, intent, handoff=step.handoff)
        text = " ".join(step.sentences)
        yield TurnEvent("done", lang, intent, reply=Reply(tid, session_id, step.outcome, intent, lang, text,
                                                          speech_text(text, lang), route=step.route, handoff=step.handoff))

    async def _auth_step(self, tid, session_id, result, lang, intent, prefix: str = "", suffix: str = "") -> AsyncIterator[TurnEvent]:
        text = f"{prefix} {auth_message(result, lang, why_said=bool(prefix))} {suffix}".strip()
        payload = auth_payload(result)
        if result.status in ("locked", "too_many_codes") and self.journeys:
            await asyncio.to_thread(self.traces.set_pending, session_id, self.journeys.offer_transfer(
                "fraud" if intent == "fraud" else "general", lang, "caller could not be verified").pending)
        yield TurnEvent("auth", lang, intent, auth=payload)
        yield TurnEvent("sentence", lang, intent, text, speech_text(text, lang))
        waiting = result.status in ("otp_sent", "need_mobile", "not_registered")
        yield TurnEvent("done", lang, intent, reply=Reply(
            tid, session_id, "auth_required" if waiting else "handoff", intent, lang, text, speech_text(text, lang),
            route="verify" if waiting else "handoff", auth=payload))

    async def verify(self, session_id: str, code: str) -> tuple[dict, str, str]:
        """Check a keypad code. Returns (auth payload, what to say, language); the caller then re-asks the
        question that was waiting (payload["pending_question"])."""
        use(for_session(session_id))
        result = await asyncio.to_thread(self.auth.verify, session_id, code)
        lang = await asyncio.to_thread(self.traces.last_language, session_id) or "en"
        message = auth_message(result, lang)
        # An open request from the last 30 days: asked about only when the caller hasn't said why they called. A caller who
        # already said "my card was stolen" is helped with that, not asked "is today's call about your open dispute?"
        # (live call 210b57c4: the question was asked and the answer then went on without waiting for a reply).
        if result.status == "verified" and result.customer and self.journeys and not (result.pending_question or "").strip():
            note = await asyncio.to_thread(self.journeys.open_request_note, result.customer, lang)
            message = f"{message} {note}".strip()
        return auth_payload(result) | {"pending_question": result.pending_question}, message, lang

    async def handoff_timeout(self, session_id: str, handoff_id: str, language: str) -> str:
        use(for_session(session_id))
        return await asyncio.to_thread(self.journeys.handoff_timeout, session_id, handoff_id, language)

    async def resend(self, session_id: str) -> tuple[dict, str, str]:
        use(for_session(session_id))
        result = await asyncio.to_thread(self.auth.resend, session_id)
        lang = await asyncio.to_thread(self.traces.last_language, session_id) or "en"
        return auth_payload(result), auth_message(result, lang), lang

    async def _say(self, tid, session_id, intent: str, lang, text: str, outcome: str) -> AsyncIterator[TurnEvent]:
        yield TurnEvent("sentence", lang, intent, text, speech_text(text, lang))
        yield TurnEvent("done", lang, intent, reply=Reply(tid, session_id, outcome, intent, lang, text, speech_text(text, lang)))

    async def search_only(self, query: str) -> dict:
        """Retrieval without answering: what the search finds for these words (the KB page and debugging)."""
        timings: dict = {}
        words = redact(query)
        reranked, fused = await self.retriever.search(words, words, timings)
        return {"timings": timings, "reranked": [h.brief() | {"text": h.text} for h in reranked],
                "fused_top": [h.brief() for h in fused[:20]]}
