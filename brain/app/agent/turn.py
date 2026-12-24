"""One turn of the Vaani agent (ADR 0006): one streamed LLM call, code-owned policy, slots, checks.

    caller's words ──► [early search, started beside the PII check]
                  ──► one streamed call: header (@dept, @lang, @do) + words
                       ├─ handover ──► a department or tool switched off: that team's colleague is offered
                       ├─ answer ──► each sentence checked, slots filled ──► spoken as it arrives
                       ├─ verify ──► the keypad step
                       ├─ read capability ──► bridge line spoken while it runs ──► second call explains the result
                       └─ action capability ──► a step of the bank's journeys: code says its lines, and the question it
                                                 leaves open; no second call
    a reply to a question code asked ──► certain in code: no call. Else the same one call reads it (`@reply`) and
                                         code decides what follows (services/open_questions.py, ADR 0006, 0007)
    the keypad code was right ──► the request that waited for it runs at once, with no call to understand it again

The engine knows no department: they are packages in app/departments/ (agent/departments.py).

Called by services/conversation.py `_turn`, which does everything before it (keypad entries, plain answers to an open
question, small talk, PII masking, call history) and after it (trace, audit, metrics).
"""

import asyncio
import hashlib
import json
import logging
import re
import time
from datetime import datetime
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

from app.adapters.llm import LLMError
from app.agent import departments, policy, prompt
from app.agent.capabilities import REGISTRY, Capability, Context, Result
from app.agent.checks import Checker, is_bridge
from app.agent.hidden import HiddenWords
from app.agent.limits import estimate_usage, within
from app.agent.memory import AgentMemory, Task
from app.agent.protocol import Header, OutputReader
from app.agent.search import EarlySearch, about_own_data, worth_searching
from app.agent.slots import Slots, holdings
from app.domain import Hit

from app.ports import BankError
from app.services import agenda, open_questions
from app.services.confirm import declines, drops_it
from app.services.content import phrase
from app.services.journeys import Step
from app.services.kbmeta import select_sources
from app.services.language import clear_language, reply_language
from app.services.numbers import speech_text
from app.services.passages import usable_passages
from app.services.says import new_request
from app.services.sentences import SentenceSplitter
from app.services.smalltalk import is_goodbye
from app.services.turns import Reply, TurnEvent

logger = logging.getLogger("app.agent")
MAX_REASKS = 2  # a question left for another topic is asked again at most twice (call 5c565b7c: three times running)


def intent_of(dept: str, capability: str, verified_used: bool, passages: int) -> str:
    """The intent label for the trace, audit and metrics (a label only: code decided the turn already)."""
    cap = REGISTRY.get(capability)
    if cap is not None and cap.intent:
        return cap.intent
    if capability == policy.RESUME:
        return "action"
    if verified_used or (cap is not None and cap.access == "verified"):
        return "personal"
    if dept == "general" and not passages:
        return "smalltalk"
    return "general"


@dataclass
class TurnInput:
    tid: str
    session_id: str | None
    raw: str  # the caller's words as heard (stays in this process: never logged, never sent to the LLM)
    question: str  # masked: what the LLM, traces and logs see
    history: list[dict]
    state: object  # services/state.CallState; `.agent` holds this agent's memory
    timings: dict
    data: dict
    early: EarlySearch | None = None
    left: dict | None = None  # the open question these words reply to or leave, if any
    cut_off: list[str] = field(default_factory=list)  # masked questions the caller talked over before any answer
    caller: tuple | None = None  # (verified customer or None, bank error or None), when it was read beside the PII check

    @property
    def after_code(self) -> bool:
        """Not the caller speaking: the request that waited for the keypad code, asked again."""
        return str(self.timings.get("input", "")).startswith("after_verification")

    @property
    def channel(self) -> str:
        return "call" if self.timings.get("input") in ("speech", "text", "after_verification") else "chat"


def _ms(t: float) -> int:
    return round((time.perf_counter() - t) * 1000)


class Agent:
    def __init__(self, llm, retriever, settings, auth=None, journeys=None, traces=None,
                 auth_step: Callable | None = None, settle_step: Callable | None = None):
        self.llm, self.retriever, self.s = llm, retriever, settings
        self.auth, self.journeys, self.traces = auth, journeys, traces
        # The keypad step and the bookkeeping of a bank step (services/conversation.py)
        self.auth_step, self.settle_step = auth_step, settle_step
        self.model = settings.agent_model or settings.answer_model
        self.hidden = HiddenWords()  # names the PII check hid, for code's own search of the caller's payees

    def early_search(self, raw: str, timings: dict) -> EarlySearch | None:
        """Started before the PII check, so both run at once."""
        if not worth_searching(raw) or policy.answered_in_code(raw) or departments.screened(raw):
            return None
        return EarlySearch(self.retriever, raw, timings)

    def leave(self, t: TurnInput) -> None:
        """Code answers this turn ("thanks", "umm", "bye") while a question is open: the question is kept (`ask_again`)."""
        reminded = is_goodbye(t.raw) and (not open_questions.urgent(t.left) or t.state.agenda_meta.get("urgent_reminded"))
        if open_questions.asks_again(t.left) and not reminded:
            mem = AgentMemory.from_dict(t.state.agent)
            self._park(t, mem)
            t.state.agent = mem.to_dict()

    async def classify(self, question: str) -> Header:
        """What the agent makes of one sentence from a caller not verified yet: nothing is run or said (the routing
        check on /journeys). One LLM call."""
        msgs = prompt.messages(question, AgentMemory(), False, None, [], [], policy.enabled(self.s))
        reader, meta = OutputReader(), {}
        stream = self.llm.stream(self.model, msgs, meta, max_tokens=self.s.agent_max_output_tokens or None,
                                 effort=self.s.agent_reasoning_effort or None)
        try:
            async for delta in within(stream, self.s.agent_llm_max_s):
                reader.feed(delta)
                if reader.runaway:
                    break
        except TimeoutError as e:
            raise LLMError("the model did not finish in time") from e
        finally:
            await stream.aclose()
        reader.flush()
        policy.reroute(reader.header, question, self.s)
        return reader.header

    async def turn(self, t: TurnInput) -> AsyncIterator[TurnEvent]:
        mem = AgentMemory.from_dict(t.state.agent)
        mem.turn += 1
        self.hidden.add(t.session_id, t.raw, t.question)
        t.cut_off = list(dict.fromkeys([*mem.cut_off, *t.cut_off]))[-2:]
        before = mem.stack()
        # a bank error: a product question is still answered; what needs the bank says so (`_verify`)
        customer, bank_error = t.caller if t.caller is not None else await self.read_caller(t.session_id)
        verified = customer is not None
        slots = holdings(customer, self.s.demo_today) if verified else Slots()
        passages = await self._early_passages(t)
        run = _Run(t, mem, slots, passages, self)
        run.bank_error = bank_error
        run.open = t.left if open_questions.department(t.left) in policy.enabled(self.s) else None
        run.customer = customer
        asked = open_questions.describe(run.open, customer)
        run.listed = agenda.open_items(t.state)[:4]
        msgs = prompt.messages(t.question, mem, verified, slots if verified else None, passages, t.history,
                               policy.enabled(self.s), asked,
                               [i["label"] or i["quote"][:80] for i in run.listed], t.cut_off)
        msgs[-1]["content"] += prompt.language_line(clear_language(t.question, run.lang))
        run.tasks_before = before
        waited = mem.take_waiting() if verified else None
        if not (waited and t.after_code and run.go_on_with(waited)):
            async for event in run.first_call(msgs, verified):
                yield event
        decision = run.decision
        if decision.action == "verify":
            async for event in self._verify(t, mem, run):
                yield event
            return
        if decision.action == "run":
            async for event in run.capability(msgs, customer):
                yield event
        elif decision.action == "refuse":
            run.data["refused_because"] = decision.reason
        async for event in run.finish():
            yield event

    async def read_caller(self, session_id: str | None) -> tuple:
        """(the verified caller or None, the bank's error or None). About 0.2 s of bank calls when verified, so
        conversation.py runs it beside the PII check, not after it."""
        if not (self.auth and session_id):
            return None, None
        try:
            return await asyncio.to_thread(self.auth.verified_customer, session_id), None
        except BankError as e:
            return None, e

    @staticmethod
    def _park(t: TurnInput, mem: AgentMemory) -> None:
        """The task stack (ADR 0006): the caller left a question of code's ("Shall I raise a complaint?") for
        something else. Unless they also said no, it is parked and asked again once that is answered."""
        left = t.left or {}
        if not open_questions.asks_again(left):
            return
        urgent = open_questions.urgent(left)
        if declines(t.raw) and (not urgent or drops_it(t.raw) or not new_request(t.raw)):
            return  # an urgent one needs a clear no: "नहीं नहीं, मुझे loan चाहिए" only changes the subject
        asked = str(left.get("question") or "")
        if asked and int(left.get("reasks") or 0) >= MAX_REASKS and not urgent:
            return  # asked again twice already and passed over each time: the caller has moved on
        if asked:
            mem.park(f"{open_questions.department(left)} request", left, asked)
            t.data["vaani_parked"] = str(left.get("kind"))

    async def ask_again(self, session_id: str, state, reply: Reply, raw: str) -> list[str]:
        """After a turn code answered (small talk): a question left for it is open again. After "umm" or "say that again"
        nothing is added; an urgent one is asked again in its own words; any other waits for the next answer."""
        mem = AgentMemory.from_dict(state.agent)
        parked = mem.parked()
        if not parked:
            return []
        if reply.outcome not in ("answered", "refused", "smalltalk") or await asyncio.to_thread(self.traces.pending, session_id):
            return []
        still = not reply.answer or parked[-1].question in reply.answer  # nothing was said, or the question itself was
        if not still and not any(x.urgent for x in parked):
            return []
        task = mem.unpark()
        state.agent = mem.to_dict()
        if task is None:
            return []
        await self.reopen(session_id, task, asked_again=not still)
        if is_goodbye(raw):
            state.agenda_meta["urgent_reminded"] = True
        return [] if still else [_resume_line(task, reply.language), task.question]

    async def reopen(self, session_id: str | None, task: Task, asked_again: bool = True) -> None:
        """A parked request's question is open again (a fresh timer): the caller's yes runs it."""
        if self.traces and session_id and task.pending:
            again = {**task.pending, "at": datetime.now().astimezone().isoformat(),
                     "reasks": int(task.pending.get("reasks") or 0) + int(asked_again)}
            await asyncio.to_thread(self.traces.set_pending, session_id, again)

    async def _early_passages(self, t: TurnInput) -> list[Hit]:
        if t.early is None:
            return []
        start = time.perf_counter()
        wait = 0 if about_own_data(t.question) else self.s.agent_search_wait_ms / 1000
        reranked = await t.early.wait(wait)
        t.timings["search_wait_ms"] = _ms(start)
        if reranked is None:
            t.data["vaani_search"] = {"ready": False}
            return []
        passages, why_none, notes = usable_passages(reranked, t.timings, self.s)
        if passages:
            passages, _ = select_sources(t.question, passages, self.s.demo_today)
            added, _ = select_sources(t.question, departments.more_passages(t.question, passages, reranked),
                                      self.s.demo_today)
            passages += added
            if added:
                notes["added"] = [h.section_path[-80:] for h in added]
        t.data["vaani_search"] = {"ready": True, "passages": len(passages), "why_none": why_none, **notes}
        t.data["retrieval"] = {**notes, "reranked": [h.brief() for h in reranked[:8]]}
        return passages

    async def _verify(self, t: TurnInput, mem: AgentMemory, run: "_Run") -> AsyncIterator[TurnEvent]:
        cap = REGISTRY[run.header.capability]
        if self.auth is None or not t.session_id:  # a question asked outside a call: nobody can be verified
            text = phrase("core.needs_verification", run.lang)
            t.data["vaani"] = run.trace("needs_verification")
            yield TurnEvent("sentence", run.lang, "personal", text, speech_text(text, run.lang))
            yield TurnEvent("done", run.lang, "personal", reply=Reply(
                t.tid, t.session_id, "needs_verification", "personal", run.lang, text, speech_text(text, run.lang),
                route="auth_required"))
            return
        if run.bank_error is not None:  # the bank's systems can't be read, so nobody can be verified or helped with data
            if cap.bank_down is None or self.journeys is None:
                raise run.bank_error
            t.data["bank_down"] = True
            async for event in run.say_step(cap, cap.bank_down(self.journeys, run.lang), None):
                yield event
            async for event in run.finish():
                yield event
            return
        result = await asyncio.to_thread(self.auth.start, t.session_id, t.question)
        mem.tasks.append(Task(cap.name, dict(run.header.args), "waiting_code", mem.turn))
        dept = run.decision.department or mem.department or "general"
        mem.department, mem.language = dept, run.lang
        mem.note(dept, t.question, "security check")
        before, after = cap.intro(run.header.args, run.lang, t.state) if cap.intro else ("", "")
        t.state.agent = mem.to_dict()
        run.keep_requests()
        t.data["vaani"] = run.trace("needs_verification")
        run.log_turn("needs_verification", [])
        async for event in self.auth_step(t.tid, t.session_id, result, run.lang, cap.intent or "personal", before,
                                          after if result.status == "otp_sent" else ""):
            yield event


class _Run:
    """The state of one agent turn: what was said, the header, the checks."""

    def __init__(self, t: TurnInput, mem: AgentMemory, slots: Slots, passages: list[Hit], agent: Agent):
        self.t, self.mem, self.slots, self.passages, self.agent = t, mem, slots, passages, agent
        self.s = agent.s
        self.header = Header()
        self.decision = policy.Decision("answer")
        self.lang = mem.language or (t.history[-1].get("language") if t.history else None) or "en"
        self.spoken: list[str] = []
        self.data = t.data
        self.capability_note: dict = {}
        self.mute = False  # the second call wrote @cannot: its words are not said
        self.second_from: int | None = None  # where the second call's sentences start in self.spoken
        self.checker = self._checker()
        self.customer = None  # the verified caller
        self.step: Step | None = None  # a bank step code said itself: its lines, the question it left open
        self.bank_error: BankError | None = None  # the bank's systems could not be read this turn
        self.early_count = len(passages)  # passages from the early search; any after these came from a capability
        self.second_header: dict | None = None  # the second call's header, kept for the record
        self.tasks_before: list[dict] = []  # the task stack when the turn started (before any request was parked)
        self.open: dict | None = None  # the question of code's own that these words may answer
        self.listed: list[dict] = []  # the open requests shown to the model, in the order it saw them
        self.refused = False  # "I won't do that" still has to be said, before the rest of the reply
        self.ack = ""  # that line, once said
        self.shown: list[str] = []  # what was said, with slots instead of the caller's values (for the next turns)
        self.calls: list[dict] = []  # each LLM call: the messages sent, what the model wrote, its reasoning summary

    @property
    def dept(self) -> str:
        return self.decision.department or self.mem.department or "general"

    @property
    def intent(self) -> str:
        return intent_of(self.dept, self.header.capability, bool(self.checker.used), len(self.passages))

    def _is_action(self) -> bool:
        cap = REGISTRY.get(self.header.capability)
        return self.decision.action == "run" and cap is not None and cap.kind == "action"

    def _checker(self, facts: list[str] | None = None) -> Checker:
        sources = "\n".join([self.t.question, *(h.text for h in self.passages), *self.slots.index, *(facts or [])])
        return Checker(self.slots, sources, self.lang)

    def go_on_with(self, task: Task) -> bool:
        """The caller entered the right code: the request that waited for it runs now, with what was understood then.
        Saves the call that would read the same words again (about a second). False: it needs the model ("my balance"
        waits as `verify`: the answer is written from the holdings)."""
        if task.capability not in REGISTRY or task.capability == "verify":
            return False
        header = Header(department=self.mem.department, capability=task.capability, args=dict(task.args))
        decision = policy.decide(header, True, self.s)
        if decision.action != "run":
            return False
        self.header, self.decision = header, decision
        self.lang = reply_language(self.t.question, None, self.lang)
        self.checker.lang = self.lang
        self.data["after_code"] = task.capability
        return True

    async def first_call(self, msgs: list[dict], verified: bool) -> AsyncIterator[TurnEvent]:
        meta: dict = {}
        t0 = time.perf_counter()
        async for event in self._stream(msgs, meta, first=True, verified=verified):
            yield event
        self.data["vaani_llm"] = [_usage(meta)]
        if broken := self._broken_request():
            # A request line code can't read ("@do will check...", office D6, 23 Dec). Nothing was said or run yet, so the
            # model is told what was wrong and writes the turn again, once. A second broken line is refused as before.
            self.data["asked_again"] = self.decision.reason
            again, meta = [*msgs, {"role": "assistant", "content": self.calls[-1]["output"]},
                           {"role": "user", "content": broken}], {}
            async for event in self._stream(again, meta, first=True, verified=verified):
                if event.kind != "understood":  # already announced
                    yield event
            self.data["vaani_llm"].append(_usage(meta))
        self.t.timings.update(llm_ttft_ms=meta.get("ttft_ms"), llm_ms=_ms(t0))

    def _broken_request(self) -> str:
        """What to tell the model about a request line code couldn't read, or "" when there is nothing to put right."""
        if self.decision.action != "refuse" or self.spoken or self.calls[-1]["usage"].get("stopped"):
            return ""  # stopped at a limit: the caller has waited long enough, no second try
        if self.open is not None and self.header.reply == "no":
            return ""  # their "no" is already noted: it is not read a second time
        name = self.header.capability
        if name and name not in REGISTRY:
            problem = f'"@do {name}" is not one of the CAPABILITIES.'
        elif self.header.bad_args:
            problem = f'The JSON after "@do {name}" could not be read.'
        else:
            return ""
        return (f"(from code, not the caller) {problem} Nothing was done or said. Write the whole reply to the caller's last "
                "words again. Use @do only with the exact name of a capability; if none fits, leave @do out.")

    def _run_with(self, args: dict) -> dict:
        return self.agent.hidden.with_payee(self.t.session_id, args, self.customer)

    async def capability(self, msgs: list[dict], customer) -> AsyncIterator[TurnEvent]:
        cap = REGISTRY[self.header.capability]
        for event in self._say_refused():
            yield event
        if not self.spoken and cap.kind == "read":  # no bridge line: never leave the caller in silence while code works
            text = phrase("core.one_moment", self.lang)
            self.spoken.append(text)
            yield TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))
        ctx = Context(question=self.t.question, settings=self.s, retriever=self.agent.retriever, customer=customer,
                      timings=self.t.timings, early_search=self.t.early, session_id=self.t.session_id,
                      lang=self.lang, journeys=self.agent.journeys, state=self.t.state, channel=self.t.channel)
        t0 = time.perf_counter()
        try:
            result = await asyncio.wait_for(cap.run(ctx, self._run_with(self.header.args)), self.s.agent_capability_timeout_s)
        except TimeoutError:
            result = Result(status="unavailable", note={"why": "timeout"})
        except Exception as e:  # noqa: BLE001 - a failed source is said plainly (D12), never as "nothing found"
            result = Result(status="unavailable", note={"why": type(e).__name__})
        self.t.timings["capability_ms"] = _ms(t0)
        self.capability_note = {"name": cap.name, "status": result.status, **result.note}
        if result.status == "unavailable" or (result.status == "not_found" and cap.name == "kb_search"):
            self.data["refused_because"] = f"{cap.name} {result.status}"
            return
        if result.step is not None:
            async for event in self.say_step(cap, result.step, customer):
                yield event
            return
        follow = list(msgs)  # the first call's messages (cached prefix), then what it said and what code found
        self.slots.add(result.slots)
        # Only passages the model has not seen yet (office 22-23 Dec: a re-search for nearly the caller's own words gave the
        # same chunks again, shown twice; the model then wrote @cannot even with the answer in passage [1])
        seen = {h.chunk_id for h in self.passages}
        new = [h for h in result.passages if h.chunk_id not in seen]
        repeated = len(result.passages) - len(new)
        self.passages = self.passages + new
        said_slots, self.checker = self.checker.used, self._checker(result.facts)
        self.checker.used += said_slots  # what the first call said stays on the record
        bridge = " ".join(self.spoken)
        follow += [{"role": "assistant", "content": f"@dept {self.header.department}\n@do {cap.name}\n{bridge}"},
                   {"role": "user", "content": prompt.result_text(cap.name, result.facts, new,
                                                                              self.t.question, repeated)}]
        meta: dict = {}
        self.second_from = len(self.spoken)
        async for event in self._stream(follow, meta, first=False, verified=customer is not None):
            yield event
        self.t.timings["llm2_ttft_ms"] = meta.get("ttft_ms")
        self.data.setdefault("vaani_llm", []).append(_usage(meta))

    async def say_step(self, cap: Capability, step: Step, customer) -> AsyncIterator[TurnEvent]:
        """A step of the bank's journeys: code's own lines, the question left open, a transfer. No second LLM call."""
        self.step = step
        if self.t.session_id:
            await self.agent.settle_step(self.t.session_id, step, self.intent, self.data, customer)
        if cap.kind == "action":
            self.data["journey"] = _journey(step)
        for text in step.sentences:
            self.spoken.append(text)
            yield TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))
        if step.handoff:
            yield TurnEvent("handoff", self.lang, self.intent, handoff=step.handoff)

    async def _stream(self, msgs, meta, first: bool, verified: bool) -> AsyncIterator[TurnEvent]:
        reader, splitter = OutputReader(), SentenceSplitter()
        stream = self.agent.llm.stream(self.agent.model, msgs, meta, max_tokens=self.s.agent_max_output_tokens or None,
                                       effort=self.s.agent_reasoning_effort or None)
        pieces = within(stream, self.s.agent_llm_max_s)
        speak = True
        raw: list[str] = []  # what the model wrote, header lines included, for the record
        try:
            try:
                async for delta in pieces:
                    raw.append(delta)
                    for kind, value in reader.feed(delta):
                        for event in self._read(kind, value, first, verified, splitter):
                            if event.kind == "understood":
                                speak = self.decision.action in ("answer", "run")
                            yield event
                    if reader.runaway:
                        meta["stopped"] = "repeating"
                        break
            except TimeoutError as e:
                meta["stopped"] = "time"
                if not raw:
                    raise LLMError(f"the model wrote nothing in {self.s.agent_llm_max_s:g} s") from e
            for kind, value in reader.flush():
                for event in self._read(kind, value, first, verified, splitter):
                    if event.kind == "understood":
                        speak = self.decision.action in ("answer", "run")
                    yield event
            if speak and not self.mute:
                for sentence in splitter.flush():
                    if meta.get("stopped") and not sentence.rstrip().endswith((".", "?", "!", "।")):
                        continue  # cut in the middle of a sentence: half a sentence is not said
                    event = self._say(sentence)
                    if event:
                        for before in self._say_refused():
                            yield before
                        yield event
        finally:
            await pieces.aclose()
            await stream.aclose()
            if meta.get("stopped"):
                estimate_usage(meta, msgs, "".join(raw))  # a stopped reply never reports its tokens: they are billed
                logger.warning("agent reply stopped at a limit", extra={"data": {"why": meta["stopped"], "written": len("".join(raw))}})
            self._record(msgs, "".join(raw), meta, first)

    def _record(self, msgs: list[dict], output: str, meta: dict, first: bool) -> None:
        """One LLM call on the record: the system message by its fingerprint (its full text on a call's first turn and
        whenever it changes; GET /v1/agent/system-prompt serves the current one), the other messages in full (masked:
        the caller's words went through the PII check, holdings have no values), the raw output and the reasoning
        summary. AGENT_TRACE_PROMPTS=false keeps only the fingerprint and the output."""
        system = "\n\n".join(m["content"] for m in msgs if m["role"] == "system")
        sha = hashlib.sha256(system.encode()).hexdigest()[:12]
        keep = bool(getattr(self.s, "agent_trace_prompts", True))
        shown = self.calls[0]["sent"] if (not first and self.calls) else 0
        rest = [m for m in msgs if m["role"] != "system"]
        entry = {"call": 1 if first else 2, "system_sha": sha, "system_chars": len(system),
                 "sent": len(rest),  # messages after the system one; call 2 = call 1's plus the ones listed
                 "messages": [dict(m) for m in rest[shown:]] if keep else [],
                 "output": output, "reasoning": meta.get("reasoning") or None, "usage": _usage(meta)}
        if keep and first and self.mem.system_sha != sha:
            entry["system"] = system
        if first:
            self.mem.system_sha = sha
        self.calls.append(entry)

    def _read(self, kind: str, value, first: bool, verified: bool, splitter: SentenceSplitter) -> list[TurnEvent]:
        """One item from the reader: the header (decided in code at once) or words (checked sentence by sentence)."""
        if kind == "header":
            event = self._on(value, first, verified)
            return [event] if event else []
        if self.mute or (first and (self.decision.action not in ("answer", "run") or self._is_action())):
            return []  # verify / refuse / an action: the model's words are not said (code says the right line)
        said = [e for e in map(self._say, splitter.feed(value)) if e]
        return (self._say_refused() + said) if said else []

    def _on(self, header: Header, first: bool, verified: bool) -> TurnEvent | None:
        """The header arrived. Code decides; nothing has been said yet, so another path can still take the turn."""
        # The caller's own words decide the language (Latin letters are never Hindi), the model's label only breaks a
        # tie (services/language.py). 20 Dec: "Mera account balance kitna hai?" -> "hi".
        self.lang = reply_language(self.t.question, header.language or None, self.lang)
        self.checker.lang = self.lang
        if not first:  # the second call only answers: any @do in it is ignored
            ran = self.capability_note.get("name", "capability")
            self.second_header = {"department": header.department, "cannot": bool(header.cannot),
                                  "capability": header.capability or None}
            if header.capability and header.capability not in REGISTRY:  # "@do not", "@do none": not a request
                header.capability = ""
            if header.cannot or header.capability:  # no answer in the result (a second @do = "let me check" again,
                self.mute = True                    # office A2 T3, 21 Dec): code says the refusal line (finish)
                self.data["refused_because"] = (f"no source after {ran}" if header.cannot
                                                else f"asked for {header.capability} again after {ran}")
            return None
        # A report the bank can't miss ("someone stole my card") is acted on whatever the model made of it, unless it is
        # already being dealt with: then these words are about the question that is open.
        alarm = departments.screened(self.t.question) if not open_questions.urgent(self.open) else None
        if alarm:
            Agent._park(self.t, self.mem)
        elif (how := self._reply_read(header)) is not None:
            self.header, self.decision = header, policy.Decision("reply", how, self.mem.department)
            return TurnEvent("understood", self.lang, "confirmation")
        if header.empty:
            raise LLMError("the model wrote nothing")
        if header.capability == policy.RESUME and not self.mem.parked():  # "go back to it" with nothing to go back to
            self.header, self.decision = header, policy.Decision("reply", "unfinished", self.mem.department)
            return TurnEvent("understood", self.lang, "confirmation")
        if not header.department:
            # The @dept line was forgotten (office smoke A1 and A3, 22 Dec, both right after the keypad code): the
            # capability's own department, else the one this call is in.
            owners = [d for d in departments.owner_of(header.capability) if d not in policy.disabled(self.s)] \
                if header.capability in REGISTRY else []
            header.department = (self.mem.department or "general") if (not owners or self.mem.department in owners) else owners[0]
            self.data["department_from"] = "code"
        if header.cannot and not header.capability and not (self.data.get("vaani_search") or {"ready": True})["ready"]:
            # "Nothing here answers it", but the early search was still running (or broke) and nothing was shown: look
            # first. The same search is waited for, not run again.
            header.capability, header.args = "kb_search", {"query": self.t.question}
            self.data["searched_by"] = "code"
        if moved := policy.reroute(header, self.t.question if alarm else "", self.s):
            self.data["rerouted_to"] = moved
        self.header = header
        self.decision = policy.decide(header, verified, self.s)
        return TurnEvent("understood", self.lang, self.intent)

    def _reply_read(self, header: Header) -> str | None:
        """What the model says the caller's words mean for code's open question. A string: code answers this turn from
        that reading (journeys.as_read; it never changes a card). None: the turn goes on as a normal request, with the
        open question parked, or dropped after a "no"."""
        how = header.reply
        if how == "unfinished" and not header.capability:  # any turn: "Can I." / "Hi. So. I want to."
            return how
        if self.open is None:
            return None
        if not how and header.capability == policy.RESUME:
            how = "yes"  # "go back to it" while it is still open
        cap = REGISTRY.get(header.capability)
        if how == "yes" and self.open["kind"] in open_questions.OFFERS and cap is not None and cap.intent != "handoff":
            how = "other"  # "yes, block my card" at "shall I connect you?" asks for something else: that is done
        self.data["reply_read"] = how or "other"
        if how in ("yes", "choose"):
            return how
        if how == "no":
            # another request may follow the "no" (a capability or words): `finish` sees whether one did
            self.refused = open_questions.asks_again(self.open)  # an offer of ours needs no "I won't do that"
            self.data["journey"] = {"declined": self.open["kind"]}
            self.t.state.mark(self.open["kind"], declined=True)
            return None
        Agent._park(self.t, self.mem)
        return None

    def _say_refused(self) -> list[TurnEvent]:
        """After a "no" with another request in it: one short "I won't", before the answer to that request."""
        if not self.refused:
            return []
        self.refused = False
        text = phrase("journey.wont_lost" if open_questions.lost_card(self.open) else "journey.wont", self.lang)
        self.ack = text  # kept apart from self.spoken: it is not an answer to the other request
        return [TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))]

    def keep_requests(self) -> None:
        """The call's one list of open requests (services/agenda.py): what the model says the caller also asked goes on
        it, what this reply covers comes off. Labels are checked like any spoken sentence."""
        for n in self.header.covers:
            if 1 <= n <= len(self.listed):
                self.listed[n - 1]["status"] = "done"
        known = {_plain(i.get("quote") or "") for i in self.t.state.agenda} | {_plain(self.t.question)}
        now = " ".join([self.t.question, *self.t.cut_off])
        earlier = [h.get("question") or "" for h in self.t.history]
        earlier += [f"{i.get('label') or ''} {i.get('quote') or ''}" for i in self.t.state.agenda]
        extra, ignored = [], []
        for a in self.header.also:
            if a["problem"] == "unrecognised_debit":
                agenda.add(self.t.state, [], unrecognised_debit=True)
                continue
            if not _plain(a["ask"]) or _plain(a["ask"]) in known:
                continue  # nothing in it ("...": the format line copied, call 3fb137b3), or known already
            if _same_request(a["ask"], self.t.question):
                continue  # the question being answered now, said another way (office D4, 23 Dec)
            if _from_earlier(a["ask"], now, earlier):
                ignored.append(a["label"] or a["ask"][:60])  # not asked now: an earlier request the model listed again
                continue
            known.add(_plain(a["ask"]))
            label = a["label"] if _plain(a["label"]) and "{" not in a["label"] and len(a["label"].split()) <= 8 else ""
            extra.append({"label": (self._checker().sentence(label) or "").rstrip(".?।") if label else "", "quote": a["ask"]})
        if extra:
            agenda.add(self.t.state, extra)
        if ignored:
            self.data["also_ignored"] = ignored
        if self.header.also:
            self.data["also_asked"] = [a["label"] or a["problem"] for a in self.header.also]

    def _say(self, sentence: str) -> TurnEvent | None:
        text = self.checker.sentence(sentence)
        if not text:
            return None
        if is_bridge(text) and (self.second_from is not None or self.decision.action == "answer"):
            # the second call can't run anything, and a first call with no @do runs nothing: a "let me check" is a
            # promise never kept (office B2, 23 Dec: Hindi minimum balance, the whole reply was "I'll look it up")
            self.checker.dropped.append({"why": "bridge", "words": len(text.split())})
            return None
        if self.lang == "hi" and is_bridge(text) and not re.search("[\u0900-\u097f]", text):
            text = phrase("core.one_moment", self.lang)  # an English "let me check" opening a Hindi reply (smoke G2)
        self.spoken.append(text)
        self.shown.append(_without_values(sentence))
        return TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))

    async def _answer_open(self) -> AsyncIterator[TurnEvent]:
        """This turn only answers code's open question. Code decides from the model's reading and says its own lines."""
        how = self.decision.reason
        left = self.open
        if left is None or self.agent.journeys is None:  # an unfinished sentence, nothing open
            step = Step([phrase("journey.go_on", self.lang)], "clarify")
        else:
            step = await asyncio.to_thread(self.agent.journeys.as_read, self.t.session_id, left, how,
                                           self._run_with(self.header.reply_args), self.lang, self.t.channel)
            await self.agent.settle_step(self.t.session_id, step, "confirmation", self.data, None)
            self.data["journey"] = _journey(step)
            if step.outcome not in ("confirm", "clarify"):
                self.t.state.mark(left["kind"], declined=step.outcome == "cancelled")
        said, outcome = step.sentences, step.outcome
        if how != "unfinished":
            self.keep_requests()
        else:  # what was cut off stays known: the caller is still in the middle of it
            self.mem.cut_off = self.t.cut_off[-2:]
        for text in said:
            yield TurnEvent("sentence", self.lang, "confirmation", text, speech_text(text, self.lang))
        if step.handoff:
            yield TurnEvent("handoff", self.lang, "confirmation", handoff=step.handoff)
        self.mem.language = self.lang
        self.mem.note(self.dept, self.t.question, outcome)
        self.t.state.agent = self.mem.to_dict()
        self.data["said_masked"] = open_questions.model_view(step)
        self.data["vaani"] = self.trace(outcome)
        self.log_turn(outcome, said)
        full = " ".join(said)
        yield TurnEvent("done", self.lang, "confirmation", reply=Reply(
            self.t.tid, self.t.session_id, outcome, "confirmation", self.lang, full, speech_text(full, self.lang),
            route=step.route, handoff=step.handoff))

    async def finish(self) -> AsyncIterator[TurnEvent]:
        if self.refused and not (self.spoken or self.header.capability or self.header.cannot or self.checker.dropped):
            self.decision = policy.Decision("reply", "no", self.dept)  # only a "no": nothing else was asked
        if self.decision.action == "reply":
            async for event in self._answer_open():
                yield event
            return
        for event in self._say_refused():
            yield event
        self.keep_requests()
        dept, intent = self.dept, self.intent
        step = self.step
        if step is not None and step.pending:
            self.mem.drop_same(step.pending)  # the caller came back to this request themselves: not asked twice
        # the task stack: a request parked earlier is asked again after this answer, unless this turn left a question
        # of its own open (an action's confirmation) or is a security check
        # "@do resume": the caller went back to it now; else it is asked again after this answer (see below)
        back = self.mem.unpark() if self.decision.action == "resume" else None
        busy = back is not None or (step is not None and (step.pending or step.handoff))
        resume = None if busy else self.mem.unpark()
        answered = [s for s in self.spoken if s]
        second = answered[self.second_from:] if self.second_from is not None else None
        if second == [] and not self.data.get("refused_because"):
            self.data["refused_because"] = "no answer after the result"  # nothing, or only "let me check" (held back)
        bridge_only = self.decision.action == "run" and self.data.get("refused_because") and (
            len(answered) <= 1 or second is not None)
        if back is not None:  # code says the parked question word for word and opens it again
            text = back.question
            yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
            await self._reopen(back)
            answered, reason = [text], None
            # the same outcome as when it was first asked: a yes/no question is "confirm", a choice is "clarify"
            outcome = "confirm" if (back.pending or {}).get("kind") in ("action", *open_questions.OFFERS) else "clarify"
        elif self.decision.action == "handover":  # switched off: code says it can't, and offers that team's colleague
            answered = [phrase("core.tools_off", self.lang)] + await self._offer_person(dept, self.decision.reason)
            for text in answered:
                yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
            outcome, reason = ("confirm" if len(answered) > 1 else "refused"), self.decision.reason
        elif step is not None and answered:  # code's lines were said; the question they end with is pending
            outcome, reason = step.outcome, None
        elif (not answered and self.header.reply in ("yes", "no", "choose") and self.open is None
              and not (self.header.cannot or self.checker.dropped or self.data.get("refused_because"))):
            # "No, no question." with nothing open: the model rightly had no words. Not a refusal
            text = phrase("journey.go_on", self.lang)
            yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
            answered, outcome, reason = [text], "clarify", None
        elif not answered or bridge_only or self.decision.action == "refuse":
            reason = (self.data.get("refused_because")
                      or (self.decision.reason if self.decision.action == "refuse" else "") or ("checks" if self.checker.dropped else "no_answer"))
            key = "core.refuse_plain" if resume else "core.unavailable" if "unavailable" in reason else "core.refuse"
            text = phrase(key, self.lang)
            yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
            if not resume:  # with a parked request, its question comes next instead of a colleague offer
                await self._offer_person(dept, reason)
            outcome, answered = ("error" if reason == "kb_search unavailable" else "refused"), answered + [text]  # an outage is not "no answer"
        else:
            outcome = "clarify" if answered[-1].rstrip().endswith("?") else "answered"
            reason = None
        own_words = open_questions.model_view(step) if step is not None else " ".join(self.shown) if back is None else ""
        if (resume is not None and resume.urgent and int((resume.pending or {}).get("reasks") or 0) >= MAX_REASKS
                and outcome in ("answered", "refused")):
            self.mem.tasks.append(resume)  # asked twice already: kept, and asked again only as the call ends
            resume = None
        if resume is not None and outcome in ("answered", "refused"):
            for text in (_resume_line(resume, self.lang), resume.question):
                yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
                answered.append(text)
            await self._reopen(resume)
        elif resume is not None:  # this turn asked something itself: the parked request waits one more turn
            self.mem.tasks.append(resume)
        self.mem.department, self.mem.language, self.mem.cut_off = dept, self.lang, []
        if resume is not None and self.data.get("vaani_resumed"):
            own_words = f"{own_words} You asked again: {open_questions.describe(resume.pending)}".strip()
        self.data["said_masked"] = f"{self.ack} {own_words or open_questions.no_digits(' '.join(answered))}".strip()
        if self.ack:
            answered = [self.ack, *answered]
        self.mem.note(dept, self.t.question, outcome)
        self.t.state.agent = self.mem.to_dict()
        self.data["vaani"] = self.trace(outcome)
        await self._record_read()
        self.log_turn(outcome, answered)
        full = " ".join(answered)
        citations = [{"chunk_id": h.chunk_id, "document": h.document_title, "section": h.section_path}
                     for h in self.passages] if self.passages and outcome not in ("refused", "confirm") else []
        yield TurnEvent("done", self.lang, intent, reply=Reply(
            self.t.tid, self.t.session_id, outcome, intent, self.lang, full, speech_text(full, self.lang),
            reason=reason, citations=citations, handoff=step.handoff if step else None,
            route=step.route if step else "handoff" if outcome == "error" else None))

    async def _record_read(self) -> None:
        """Audit: which of the verified caller's own details were said in this turn (by kind, never the values)."""
        used = sorted({re.sub(r"\.\d+", "", slot) for slot in self.checker.used})
        if used and self.customer is not None and self.agent.auth and self.t.session_id:
            self.data["contains_customer_data"] = True
            await asyncio.to_thread(self.agent.auth.record_read, self.t.session_id, self.customer, self.dept, used)

    async def _reopen(self, task) -> None:
        await self.agent.reopen(self.t.session_id, task)
        self.data["vaani_resumed"] = str((task.pending or {}).get("kind"))

    async def _offer_person(self, dept: str, reason: str) -> list[str]:
        """A colleague is offered: a "yes" next turn transfers, in code. Returns the offer's own
        sentence ("I can connect you to our deposits team. Shall I?"), which the refusal line doesn't need (it asks
        already) and the tools-off line does."""
        journeys, traces = self.agent.journeys, self.agent.traces
        if not (journeys and traces and self.t.session_id):
            return []
        found = departments.get(dept)
        team = found.team if found else "general"
        offer = journeys.offer_transfer(team, self.lang, f"the agent could not answer ({reason})")
        await asyncio.to_thread(traces.set_pending, self.t.session_id, offer.pending)
        return list(offer.sentences)

    def trace(self, outcome: str) -> dict:
        return {"engine": "vaani", "intent": self.intent, "department": self.dept, "filed_as": self.header.department,
                "capability": self.capability_note or (self.header.capability or None),
                "decision": self.decision.action, "decision_reason": self.decision.reason, "outcome": outcome,
                "slots_used": sorted(set(self.checker.used)), "dropped": self.checker.dropped,
                "passages": len(self.passages), "language": self.lang, "turn": self.mem.turn,
                # what the model was given and what a second call wrote, so a refusal can be explained from the record
                # (office A2 T4, 21 Dec: the FD senior rate was refused after a search and nothing showed why)
                "passages_seen": passages_seen(self.passages, self.early_count, self.t.question),
                "second_header": self.second_header,
                # how the turn was made, step by step (the console's details and /calls show it)
                "header": {"department": self.header.department,
                           "language": self.header.language or None, "capability": self.header.capability or None,
                           "args": self.header.args, "bad_args": self.header.bad_args, "cannot": self.header.cannot,
                           **({"reply": self.header.reply, "reply_args": self.header.reply_args} if self.header.reply else {}),
                           **({"also": self.header.also} if self.header.also else {})},
                "tasks_before": self.tasks_before, "tasks_after": self.mem.stack(),
                "resumed": self.data.get("vaani_resumed"), "parked": self.data.get("vaani_parked"),
                "calls": self.calls}

    def log_turn(self, outcome: str, said: list[str]) -> None:
        """One readable block per turn on the console (AGENT_LOG_TURNS: off | summary | full). Masked like every
        log line; the system message only by its fingerprint (its text: /calls or GET /v1/agent/system-prompt).
        With a verified caller, or a bank question, "said" is what the model may read of the reply: no amounts, no names."""
        mode = str(getattr(self.s, "agent_log_turns", "summary") or "off").lower()
        if mode == "off":
            return
        h = self.header
        do = f"@do {h.capability} {json.dumps(h.args, ensure_ascii=False)}" if h.capability else "(no @do)"
        rows = [("caller", self.t.question),
                ("header", f"@dept {h.department or '-'} . @lang {h.language or '-'}"
                           f"{' . @reply ' + h.reply if h.reply else ''} . {do}{' . @cannot' if h.cannot else ''}"
                           + "".join(f" . @also {json.dumps(a, ensure_ascii=False)}" for a in h.also)),
                ("decision", f"{self.decision.action}{' (' + self.decision.reason + ')' if self.decision.reason else ''}"
                             f" -> department {self.dept}"),
                ("tasks", f"{_stack_line(self.tasks_before)}  ->  {_stack_line(self.mem.stack())}")]
        if self.data.get("vaani_parked") or self.data.get("vaani_resumed"):
            rows.append(("stack", (f"parked the open {self.data['vaani_parked']} question (caller asked something else)"
                                   if self.data.get("vaani_parked") else "")
                         + ("; " if self.data.get("vaani_parked") and self.data.get("vaani_resumed") else "")
                         + (f"asked the {self.data['vaani_resumed']} question again" if self.data.get("vaani_resumed")
                            else "")))
        if self.capability_note:
            rows.append(("capability", json.dumps(self.capability_note, ensure_ascii=False)[:300]))
        if self.passages:
            rows.append(("passages", "; ".join(f"[{i}] {h2.section_path[-50:]}" for i, h2 in enumerate(self.passages, 1))))
        for c in self.calls:
            u = c["usage"]
            thinking = f" (thinking {u['reasoning_tokens']})" if u.get("reasoning_tokens") is not None else ""
            rows.append((f"llm {c['call']}", f"{u.get('api', '-')} . first token {u.get('ttft_ms')} ms"
                         f"{' (accepted ' + str(u['accepted_ms']) + ' ms)' if u.get('accepted_ms') is not None else ''} . in "
                         f"{u.get('prompt_tokens')} (cached {u.get('cache_read_tokens', 0)}) . out "
                         f"{u.get('completion_tokens')}{thinking}{' . hedged' if u.get('hedged') else ''}"
                         f"{' . STOPPED: ' + u['stopped'] if u.get('stopped') else ''} . system {c['system_sha']}"))
            if c.get("reasoning"):
                rows.append((f"reasoning {c['call']}", " ".join(c["reasoning"].split())[: 2000 if mode == "full" else 400]))
            if mode == "full":
                for m in c["messages"]:
                    rows.append((f"sent {c['call']} {m['role']}", m["content"]))
                rows.append((f"wrote {c['call']}", c["output"]))
        if self.data.get("asked_again"):
            rows.append(("asked again", self.data["asked_again"]))
        if self.checker.dropped:  # sentences the caller never heard, and why (office D10, 23 Dec: the log couldn't say)
            rows.append(("held back", json.dumps(self.checker.dropped, ensure_ascii=False)[:400]))
        if self.data.get("also_ignored"):
            rows.append(("not asked now", "; ".join(self.data["also_ignored"])))
        if self.data.get("refused_because"):
            rows.append(("refused", self.data["refused_because"]))
        private = self.customer is not None or any(self.data.get(k) for k in ("contains_customer_data", "journey", "vaani_resumed"))
        rows.append(("said", self.data.get("said_masked", "") if private else " ".join(said)))
        rows.append(("outcome", outcome))
        width = max(len(k) for k, _ in rows)
        body = "\n".join(f"  {k:<{width}} | " + str(v).replace("\n", "\n  " + " " * width + " | ") for k, v in rows)
        logger.info(f"Vaani turn {self.mem.turn} ({self.dept}, {self.lang})\n{body}")


def _same_request(ask: str, question: str) -> bool:
    """The "other" request is the caller's whole question again: nearly every word of the question is in it."""
    asked, said = set(_plain(ask).split()), set(_plain(question).split())
    return len(said) >= 3 and len(said & asked) >= 0.8 * len(said)


def _from_earlier(ask: str, now: str, earlier: list[str]) -> bool:
    """The "other" request was not made in these words but in an earlier turn (call 3fb137b3: "FD rate" listed again on
    four turns about loans and cards). Compared, not looked up: words the caller has never said at all (a translation)
    are kept, and so is a request with half its words in this turn."""
    words = set(_plain(ask).split())

    def share(text: str) -> float:
        return len(words & set(_plain(text).split())) / len(words)

    return share(now) < 0.5 and max(map(share, earlier), default=0.0) > share(now)


def _resume_line(task: Task, lang: str) -> str:
    """The words before a parked question is asked again: different the second time (call 5c565b7c said the same twice)."""
    return phrase("core.resume_again" if int((task.pending or {}).get("reasks") or 0) else "core.resume", lang)


_HOLDING_SLOT = re.compile(r"^(name|rm\.name|(acct|chg|dc|fd|loan|cc)\.\d+\.[a-z0-9_]+)$")


def _without_values(sentence: str) -> str:
    """A reply as the next turns' model reads it: the slots it wrote, never what they held. A slot that only lived for
    that turn (one transaction) becomes "(value)", so it is not used again."""
    return re.sub(r"\{([^{}]*)\}", lambda m: m.group(0) if _HOLDING_SLOT.match(m.group(1)) else "(value)", sentence).strip()


def _journey(step: Step) -> dict:
    return {**step.data, **({"waiting_for": step.pending["kind"]} if step.pending else {})}


def _plain(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def _stack_line(stack: list[dict]) -> str:
    if not stack:
        return "[]"
    return "[" + "; ".join(f"{x['capability']}{' ' + json.dumps(x['args'], ensure_ascii=False) if x.get('args') else ''}"
                           f" {x['status']} T{x['turn']}"
                           + (f" waits {x['waiting_for']}" if x.get("waiting_for") else "") for x in stack) + "]"


def _usage(meta: dict) -> dict:
    return {k: meta.get(k) for k in ("model", "api", "ttft_ms", "latency_ms", "prompt_tokens", "cache_read_tokens",
                                      "cache_write_tokens", "completion_tokens", "reasoning_tokens", "accepted_ms", "hedged", "hedge_winner",
                                      "stopped", "usage_estimated")
            if meta.get(k) is not None}


def passages_seen(passages: list[Hit], early: int, question: str) -> list[dict]:
    """Each passage the model read: where it came from (the early search or a capability), its document and section,
    its search score, and the note code added under it (deposits: the rate row for the tenure asked). No caller data:
    passages are the bank's own documents."""
    seen = []
    for i, h in enumerate(passages):
        note = departments.passage_notes(question, h.text) if question else ""
        seen.append({"from": "early" if i < early else "search", "doc": (h.document_title or "")[:60],
                     "section": (h.section_path or "")[:80],
                     "score": round(h.dense_score, 3) if isinstance(h.dense_score, (int, float)) else None,
                     "note": note[:160]})
    return seen
