"""One turn of the Vaani agent (ADR 0040, 0041): one streamed LLM call, code-owned policy, slots, checks.

    caller's words ──► [early search, started beside the PII check]
                  ──► one streamed call: header (@dept, @lang, @do) + words
                       ├─ not a Vaani department ──► NotMine: v1 takes the turn (nothing was said yet)
                       ├─ answer ──► each sentence checked, slots filled ──► spoken as it arrives
                       ├─ verify ──► the keypad step (v1's, unchanged)
                       ├─ read capability ──► bridge line spoken while it runs ──► second call explains the result
                       └─ action capability ──► code says the locked lines (confirmation question); no second call;
                                                 the caller's "yes" is read in code next turn (v1's executor)

The engine knows no department: they are packages in app/departments/ (agent/departments.py).

Plugged into v1's turn (services/conversation.py `_turn`) where v1 would read a new request: everything before it
(keypad entries, yes/no to a question v1 asked, PII masking, call history) and after it (trace, audit, metrics) is
shared, not copied.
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

from app.agent import departments, policy, prompt
from app.agent.capabilities import REGISTRY, Context, Result
from app.agent.checks import Checker, is_bridge
from app.agent.memory import AgentMemory, Task, is_lost_card
from app.agent.protocol import Header, OutputReader
from app.agent.search import EarlySearch, about_own_data, worth_searching
from app.agent.slots import Slots, holdings
from app.domain import Hit
from app.services import agenda
from app.services.confirm import declines, drops_it
from app.services.content import phrase
from app.services.dialogue import describe_facts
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
    """v1's intent label for the trace, audit and metrics (a label only: code decided the turn already)."""
    cap = REGISTRY.get(capability)
    if (cap is not None and cap.kind == "action") or capability == policy.RESUME:
        return "action"
    if verified_used or (cap is not None and cap.access == "verified"):
        return "personal"
    if dept == "general" and not passages:
        return "smalltalk"
    return "general"


class NotMine(Exception):
    """This turn belongs to v1. Raised only before the agent has said anything."""


@dataclass
class TurnInput:
    tid: str
    session_id: str | None
    raw: str  # the caller's words as heard (stays in this process: never logged, never sent to the LLM)
    question: str  # masked: what the LLM, traces and logs see
    history: list[dict]
    facts: dict
    state: object  # services/state.CallState; `.agent` holds this agent's memory
    timings: dict
    data: dict
    early: EarlySearch | None = None
    left: dict | None = None  # the open question these words reply to or leave (v1's pending holder), if any
    cut_off: list[str] = field(default_factory=list)  # masked questions the caller talked over before any answer


def _ms(t: float) -> int:
    return round((time.perf_counter() - t) * 1000)


class Agent:
    def __init__(self, llm, retriever, settings, auth=None, journeys=None, traces=None,
                 auth_step: Callable | None = None):
        self.llm, self.retriever, self.s = llm, retriever, settings
        self.auth, self.journeys, self.traces = auth, journeys, traces
        self.auth_step = auth_step  # v1's keypad step (Conversation._auth_step): one implementation for both engines
        self.model = settings.agent_model or settings.answer_model

    def early_search(self, raw: str, timings: dict) -> EarlySearch | None:
        """Started by v1's turn before the PII check, so both run at once."""
        if not worth_searching(raw) or policy.stays_with_v1(raw):
            return None
        return EarlySearch(self.retriever, raw, timings)

    async def turn(self, t: TurnInput) -> AsyncIterator[TurnEvent]:
        why = policy.stays_with_v1(t.question)
        if why:
            # "thanks", "bye" at "which card?": v1 answers, then it is asked again (at a goodbye, once)
            if is_lost_card(t.left) and why != "risk" and not (is_goodbye(t.raw) and t.state.agenda_meta.get("lost_reminded")):
                mem = AgentMemory.from_dict(t.state.agent)
                self._park(t, mem)
                t.state.agent = mem.to_dict()
            raise NotMine(why)
        mem = AgentMemory.from_dict(t.state.agent)
        mem.turn += 1
        t.cut_off = list(dict.fromkeys([*mem.cut_off, *t.cut_off]))[-2:]
        before = mem.stack()
        customer = await asyncio.to_thread(self.auth.verified_customer, t.session_id) if (self.auth and t.session_id) else None
        verified = customer is not None
        slots = holdings(customer, self.s.demo_today) if verified else Slots()
        passages = await self._early_passages(t)
        run = _Run(t, mem, slots, passages, self)
        run.open = t.left if departments.guarding(str((t.left or {}).get("kind") or "")) else None
        asked = self.journeys.open_question(run.open, customer) if (run.open and self.journeys) else ""
        run.listed = agenda.open_items(t.state)[:4]
        msgs = prompt.messages(t.question, mem, verified, slots if verified else None, passages, t.history,
                               describe_facts(t.facts), policy.enabled(self.s), asked,
                               [agenda.label(i, "en") for i in run.listed], t.cut_off)
        msgs[-1]["content"] += prompt.language_line(clear_language(t.question, run.lang))
        run.tasks_before = before
        try:
            async for event in run.first_call(msgs, verified):
                yield event
        except NotMine:  # v1 takes the turn: keep what the model wrote, so the record says why
            t.data["vaani_wrote"] = run.calls[-1]["output"][:500] if run.calls else ""
            if any(x.lost_card for x in mem.tasks):  # kept for `ask_lost_card` after v1's answer
                t.state.agent = mem.to_dict()
            raise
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
        if verified:
            for task in mem.tasks:
                if task.status == "waiting_code":
                    task.status = "done"
            mem.tasks = [x for x in mem.tasks if x.status != "done"]
        async for event in run.finish():
            yield event

    @staticmethod
    def _park(t: TurnInput, mem: AgentMemory) -> None:
        """The task stack (ADR 0041): the caller left a guarded question ("Shall I block your card?") with a side
        question. Unless they also said no, it is parked and asked again once the side question is answered."""
        left = t.left or {}
        dept = departments.guarding(str(left.get("kind") or ""))
        if not dept:
            return
        if declines(t.raw) and (not is_lost_card(left) or drops_it(t.raw) or not new_request(t.raw)):
            return  # a lost card needs a clear no: "नहीं नहीं, मुझे loan चाहिए" only changes the subject
        asked = str(left.get("question") or "") or (str(t.history[-1].get("answer") or "") if t.history else "")
        if asked.startswith("("):  # history's privacy placeholder, not words to say again (C1.3, 22 Dec)
            asked = ""
        if asked and int(left.get("reasks") or 0) >= MAX_REASKS and not is_lost_card(left):
            return  # asked again twice already and passed over each time: the caller has moved on
        if asked:
            mem.park(f"{dept} request", left, asked)
            t.data["vaani_parked"] = str(left.get("kind"))

    async def ask_lost_card(self, session_id: str, state, reply: Reply, raw: str) -> list[str]:
        """After a turn v1 answered: a lost card left for that question is asked about again, in its own words. Empty
        when there is none, or when the turn left something else open (then it waits for a later turn)."""
        mem = AgentMemory.from_dict(state.agent)
        if not any(x.lost_card for x in mem.tasks):
            return []
        if reply.intent == "fraud":  # the fraud steps started again from the caller's own words: they carry it now
            mem.drop_lost_card()
            state.agent = mem.to_dict()
            return []
        if reply.outcome not in ("answered", "refused", "smalltalk") or await asyncio.to_thread(self.traces.pending, session_id):
            return []
        task = mem.take_lost_card()
        state.agent = mem.to_dict()
        await self.reopen(session_id, task)
        if is_goodbye(raw):
            state.agenda_meta["lost_reminded"] = True
        if not reply.answer or task.question in reply.answer:  # "umm", or "say that again": open again, nothing to add
            return []
        return [_resume_line(task, reply.language), task.question]

    async def reopen(self, session_id: str | None, task: Task) -> None:
        """A parked request's question is open again (v1's pending holder, a fresh timer): the caller's yes runs it."""
        if self.traces and session_id and task.pending:
            again = {**task.pending, "at": datetime.now().astimezone().isoformat(),
                     "reasks": int(task.pending.get("reasks") or 0) + 1}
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
        result = await asyncio.to_thread(self.auth.start, t.session_id, t.question)
        mem.tasks.append(Task(run.header.capability if run.header.capability != "verify" else "verify",
                              dict(run.header.args), "waiting_code", mem.turn))
        dept = run.decision.department or mem.department or "general"
        mem.department = dept
        mem.note(dept, t.question, "security check")
        t.state.agent = mem.to_dict()
        run.keep_requests()
        t.data["vaani"] = run.trace("needs_verification")
        run.log_turn("needs_verification", [])
        async for event in self.auth_step(t.tid, t.session_id, result, run.lang, "personal"):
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
        self.action: Result | None = None  # an action capability's result: code's lines, the question it left open
        self.early_count = len(passages)  # passages from the early search; any after these came from a capability
        self.second_header: dict | None = None  # the second call's header, kept for the record
        self.tasks_before: list[dict] = []  # the task stack when the turn started (before any request was parked)
        self.open: dict | None = None  # the question of code's own that these words may answer
        self.listed: list[dict] = []  # the open requests shown to the model, in the order it saw them
        self.refused = ""  # the line that says "I won't", still to be said before the rest of the reply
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

    async def first_call(self, msgs: list[dict], verified: bool) -> AsyncIterator[TurnEvent]:
        meta: dict = {}
        t0 = time.perf_counter()
        async for event in self._stream(msgs, meta, first=True, verified=verified):
            yield event
        self.t.timings.update(llm_ttft_ms=meta.get("ttft_ms"), llm_ms=_ms(t0))
        self.data["vaani_llm"] = [_usage(meta)]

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
                      lang=self.lang, journeys=self.agent.journeys)
        t0 = time.perf_counter()
        try:
            result = await asyncio.wait_for(cap.run(ctx, self.header.args), self.s.agent_capability_timeout_s)
        except TimeoutError:
            result = Result(status="unavailable", note={"why": "timeout"})
        except Exception as e:  # noqa: BLE001 - a failed source is said plainly (D12), never as "nothing found"
            result = Result(status="unavailable", note={"why": type(e).__name__})
        self.t.timings["capability_ms"] = _ms(t0)
        self.capability_note = {"name": cap.name, "status": result.status, **result.note}
        if result.status == "unavailable" or (result.status == "not_found" and cap.name == "kb_search"):
            self.data["refused_because"] = f"{cap.name} {result.status}"
            return
        if cap.kind == "read" and result.say:  # code asks first (which account?): its own line, no second call
            self.action = result
            for text in result.say:
                self.spoken.append(text)
                yield TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))
            return
        if cap.kind == "action":  # code's own lines (v1's card journey): said as they are, no second call
            self.action = result
            for text in result.say:
                self.spoken.append(text)
                yield TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))
            traces = self.agent.traces
            if traces and self.t.session_id:
                await asyncio.to_thread(traces.set_pending, self.t.session_id, result.pending)
            self.data["journey"] = {**result.note, **({"waiting_for": result.pending["kind"]} if result.pending else {})}
            return
        follow = list(msgs)  # the first call's messages (cached prefix), then what it said and what code found
        self.slots.add(result.slots)
        # Only passages the model has not seen yet (office 22-23 Dec: a re-search for nearly the caller's own words gave the
        # same chunks again, shown twice; the model then wrote @cannot even with the answer in passage [1])
        seen = {h.chunk_id for h in self.passages}
        new = [h for h in result.passages if h.chunk_id not in seen]
        repeated = len(result.passages) - len(new)
        self.passages = self.passages + new
        self.checker = self._checker(result.facts)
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

    async def _stream(self, msgs, meta, first: bool, verified: bool) -> AsyncIterator[TurnEvent]:
        reader, splitter = OutputReader(), SentenceSplitter()
        stream = self.agent.llm.stream(self.agent.model, msgs, meta, effort=self.s.agent_reasoning_effort or None)
        speak = True
        raw: list[str] = []  # what the model wrote, header lines included, for the record
        try:
            async for delta in stream:
                raw.append(delta)
                for kind, value in reader.feed(delta):
                    for event in self._read(kind, value, first, verified, splitter):
                        if event.kind == "understood":
                            speak = self.decision.action in ("answer", "run")
                        yield event
            for kind, value in reader.flush():
                for event in self._read(kind, value, first, verified, splitter):
                    if event.kind == "understood":
                        speak = self.decision.action in ("answer", "run")
                    yield event
            if speak and not self.mute:
                for sentence in splitter.flush():
                    event = self._say(sentence)
                    if event:
                        for before in self._say_refused():
                            yield before
                        yield event
        finally:
            await stream.aclose()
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
        """The header arrived. Code decides; nothing has been said yet, so a v1 department can still hand over."""
        # The caller's own words decide the language (Latin letters are never Hindi), the model's label only breaks a
        # tie: the same rule as v1 (services/language.py). Groq, 20 Dec: "Mera account balance kitna hai?" -> "hi".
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
        if (how := self._reply_read(header)) is not None:
            self.header, self.decision = header, policy.Decision("reply", how, self.mem.department)
            return TurnEvent("understood", self.lang, "confirmation")
        if header.capability == policy.RESUME and not any(x.status == "parked" for x in self.mem.tasks):
            # "@do resume" right after the keypad code, with nothing parked: the caller means the request that was
            # waiting for the code. Code runs that one (office C1, 23 Dec: the block was refused as "no details").
            waiting = [x for x in self.mem.tasks if x.status == "waiting_code" and x.capability not in ("verify", policy.RESUME)]
            if waiting:
                header.capability, header.args = waiting[-1].capability, dict(waiting[-1].args)
                self.data["resume_meant"] = waiting[-1].capability
            elif not header.department:  # nothing to go back to, and no department: not a turn Vaani can answer
                raise NotMine("nothing to resume")
        if not header.department and not header.empty and (header.capability in REGISTRY or self.mem.turn > 1):
            # The @dept line was forgotten (office smoke A1 and A3, 22 Dec, both right after the keypad code): the
            # capability's own department, else the one this call is in. Before, v1 redid the turn (3-4 s).
            owners = [d for d in departments.owner_of(header.capability) if d not in policy.disabled(self.s)] \
                if header.capability in REGISTRY else []
            header.department = self.mem.department if (not owners or self.mem.department in owners) else owners[0]
            self.data["department_from"] = "code"
        self.header = header
        self.decision = policy.decide(header, verified, self.s)
        if self.decision.action == "v1":
            raise NotMine(self.decision.reason)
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
        self.data["reply_read"] = how or "other"
        if how in ("yes", "choose"):
            return how
        if how == "no":
            if header.department in ("", "other") and not header.capability and header.other in ("", "fraud"):
                return how
            # another request may follow the "no" (a capability, words, or another team's request): `finish` sees whether
            # one did
            step = self.agent.journeys.declined(self.open, self.lang)
            self.refused, self.t.data["journey"] = "said once", dict(step.data)
            self.t.state.mark(str(self.open.get("kind")), declined=True)
            return None
        Agent._park(self.t, self.mem)
        return None

    def _say_refused(self) -> list[TurnEvent]:
        """After a "no" with another request in it: one short "I won't", before the answer to that request."""
        if not self.refused:
            return []
        self.refused = ""
        lost = is_lost_card(self.open)
        text = phrase("journey.wont_lost" if lost else "journey.wont", self.lang)
        self.ack = text  # kept apart from self.spoken: it is not an answer to the other request
        return [TurnEvent("sentence", self.lang, self.intent, text, speech_text(text, self.lang))]

    def keep_requests(self) -> None:
        """The call's one list of open requests (services/agenda.py): what the model says the caller also asked goes on
        it, what this reply covers comes off. Labels are checked like any spoken sentence."""
        for n in self.header.covers:
            if 1 <= n <= len(self.listed):
                self.listed[n - 1]["status"] = "done"
        known = {_plain(i.get("quote") or "") for i in self.t.state.agenda} | {_plain(self.t.question)}
        extra = []
        for a in self.header.also:
            if a["problem"] == "unrecognised_debit":
                if not any(i.get("kind") == "followup_unrecognised_debit" for i in self.t.state.agenda):
                    agenda.add(self.t.state, [], followup="unrecognised_debit")
                continue
            if not a["ask"].strip() or _plain(a["ask"]) in known:
                continue
            known.add(_plain(a["ask"]))
            label = a["label"] if "{" not in a["label"] and len(a["label"].split()) <= 8 else ""
            extra.append({"label": (self._checker().sentence(label) or "").rstrip(".?।") if label else "", "quote": a["ask"]})
        if extra:
            for item in agenda.add(self.t.state, [], extra_asks=extra):
                item["via"] = "vaani"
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
            text = phrase("journey.go_on", self.lang)
            said, outcome = [text], "clarify"
        else:
            step = await asyncio.to_thread(self.agent.journeys.as_read, self.t.session_id, left, how,
                                           self.header.reply_args, self.lang)
            await asyncio.to_thread(self.agent.traces.set_pending, self.t.session_id, step.pending)
            self.data["journey"] = {**step.data, **({"waiting_for": step.pending["kind"]} if step.pending else {})}
            said, outcome = step.sentences, step.outcome
            if outcome == "cancelled":
                self.t.state.mark(str(left.get("kind")), declined=True)
        if how != "unfinished":
            self.keep_requests()
        else:  # what was cut off stays known: the caller is still in the middle of it
            self.mem.cut_off = self.t.cut_off[-2:]
        for text in said:
            yield TurnEvent("sentence", self.lang, "confirmation", text, speech_text(text, self.lang))
        self.mem.language = self.lang
        self.mem.note(self.dept, self.t.question, outcome)
        self.t.state.agent = self.mem.to_dict()
        self.data["said_masked"] = _no_digits(" ".join(said))
        self.data["vaani"] = self.trace(outcome)
        self.log_turn(outcome, said)
        full = " ".join(said)
        yield TurnEvent("done", self.lang, "confirmation", reply=Reply(
            self.t.tid, self.t.session_id, outcome, "confirmation", self.lang, full, speech_text(full, self.lang)))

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
        if self.action is not None and self.header.args.get("type") == "block":
            self.mem.drop_lost_card()  # the caller came back to blocking a card themselves: not asked twice
        # the task stack: a request parked earlier is asked again after this answer, unless this turn left a question
        # of its own open (an action's confirmation) or is a security check
        # "@do resume": the caller went back to it now; else it is asked again after this answer (see below)
        back = self.mem.unpark() if self.decision.action == "resume" else None
        resume = None if (back is not None or (self.action is not None and self.action.pending)) else self.mem.unpark()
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
            outcome = "confirm" if (back.pending or {}).get("kind") == "action" else "clarify"
        elif self.decision.action == "handover":  # AGENT_TOOLS=off: code says it can't, and offers that team's colleague
            answered = [phrase("core.tools_off", self.lang)] + await self._offer_person(dept, self.decision.reason)
            for text in answered:
                yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
            outcome, reason = ("confirm" if len(answered) > 1 else "refused"), self.decision.reason
        elif self.action is not None and answered:  # an action: code's lines were said; its question is pending
            outcome, reason = self.action.outcome or "answered", None
        elif not answered or bridge_only or self.decision.action == "refuse":
            reason = (self.data.get("refused_because") or (self.decision.reason if self.decision.action == "refuse" else "")
                      or ("checks" if self.checker.dropped else "no_answer"))
            key = "core.refuse_plain" if resume else "core.unavailable" if "unavailable" in reason else "core.refuse"
            text = phrase(key, self.lang)
            yield TurnEvent("sentence", self.lang, intent, text, speech_text(text, self.lang))
            if not resume:  # with a parked request, its question comes next instead of a colleague offer
                await self._offer_person(dept, reason)
            outcome, answered = "refused", answered + [text]
        else:
            outcome = "clarify" if answered[-1].rstrip().endswith("?") else "answered"
            reason = None
        own_words = " ".join(self.shown) if (self.action is None and back is None) else ""
        if self.action is not None:  # code's own lines: an action's without digits, a read's not at all (they hold values)
            own_words = (_no_digits(" ".join(self.action.say)) if self._is_action() else "(you read them their transactions)")
        if (resume is not None and resume.lost_card and int((resume.pending or {}).get("reasks") or 0) >= MAX_REASKS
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
            own_words = f"{own_words} {_no_digits(resume.question)}".strip()
        self.data["said_masked"] = f"{self.ack} {own_words or _no_digits(' '.join(answered))}".strip()
        if self.ack:
            answered = [self.ack, *answered]
        self.mem.note(dept, self.t.question, outcome)
        self.t.state.agent = self.mem.to_dict()
        self.data["vaani"] = self.trace(outcome)
        self.log_turn(outcome, answered)
        full = " ".join(answered)
        citations = [{"chunk_id": h.chunk_id, "document": h.document_title, "section": h.section_path}
                     for h in self.passages] if self.passages and outcome not in ("refused", "confirm") else []
        yield TurnEvent("done", self.lang, intent, reply=Reply(
            self.t.tid, self.t.session_id, outcome, intent, self.lang, full, speech_text(full, self.lang),
            reason=reason, citations=citations))

    async def _reopen(self, task) -> None:
        await self.agent.reopen(self.t.session_id, task)
        self.data["vaani_resumed"] = str((task.pending or {}).get("kind"))

    async def _offer_person(self, dept: str, reason: str) -> list[str]:
        """A colleague is offered: a "yes" next turn transfers, in code (v1's pending offer). Returns the offer's own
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
        return {"engine": "vaani", "department": self.dept, "filed_as": self.header.department, "other": self.header.other,
                "capability": self.capability_note or (self.header.capability or None),
                "decision": self.decision.action, "decision_reason": self.decision.reason, "outcome": outcome,
                "slots_used": sorted(set(self.checker.used)), "dropped": self.checker.dropped,
                "passages": len(self.passages), "language": self.lang, "turn": self.mem.turn,
                # what the model was given and what a second call wrote, so a refusal can be explained from the record
                # (office A2 T4, 21 Dec: the FD senior rate was refused after a search and nothing showed why)
                "passages_seen": passages_seen(self.passages, self.early_count, self.t.question),
                "second_header": self.second_header,
                # how the turn was made, step by step (the console's details and /calls show it)
                "header": {"department": self.header.department, "other": self.header.other or None,
                           "language": self.header.language or None, "capability": self.header.capability or None,
                           "args": self.header.args, "bad_args": self.header.bad_args, "cannot": self.header.cannot,
                           **({"reply": self.header.reply, "reply_args": self.header.reply_args} if self.header.reply else {}),
                           **({"also": self.header.also} if self.header.also else {})},
                "tasks_before": self.tasks_before, "tasks_after": self.mem.stack(),
                "resumed": self.data.get("vaani_resumed"), "parked": self.data.get("vaani_parked"),
                "calls": self.calls}

    def log_turn(self, outcome: str, said: list[str]) -> None:
        """One readable block per turn on the console (AGENT_LOG_TURNS: off | summary | full). Masked like every
        log line; the system message only by its fingerprint (its text: /calls or GET /v1/agent/system-prompt)."""
        mode = str(getattr(self.s, "agent_log_turns", "summary") or "off").lower()
        if mode == "off":
            return
        h = self.header
        do = f"@do {h.capability} {json.dumps(h.args, ensure_ascii=False)}" if h.capability else "(no @do)"
        rows = [("caller", self.t.question),
                ("header", f"@dept {h.department or '-'}{' ' + h.other if h.other else ''} . @lang {h.language or '-'}"
                           f" . {do}{' . @cannot' if h.cannot else ''}"),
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
            rows.append((f"llm {c['call']}", f"{u.get('api', '-')} . first token {u.get('ttft_ms')} ms . in "
                         f"{u.get('prompt_tokens')} (cached {u.get('cache_read_tokens', 0)}) . out "
                         f"{u.get('completion_tokens')}{' . hedged' if u.get('hedged') else ''} . system {c['system_sha']}"))
            if c.get("reasoning"):
                rows.append((f"reasoning {c['call']}", " ".join(c["reasoning"].split())[: 2000 if mode == "full" else 400]))
            if mode == "full":
                for m in c["messages"]:
                    rows.append((f"sent {c['call']} {m['role']}", m["content"]))
                rows.append((f"wrote {c['call']}", c["output"]))
        if self.data.get("refused_because"):
            rows.append(("refused", self.data["refused_because"]))
        rows.append(("said", " ".join(said)))
        rows.append(("outcome", outcome))
        width = max(len(k) for k, _ in rows)
        body = "\n".join(f"  {k:<{width}} | " + str(v).replace("\n", "\n  " + " " * width + " | ") for k, v in rows)
        logger.info(f"Vaani turn {self.mem.turn} ({self.dept}, {self.lang})\n{body}")


def _resume_line(task: Task, lang: str) -> str:
    """The words before a parked question is asked again: different the second time (call 5c565b7c said the same twice)."""
    return phrase("core.resume_again" if int((task.pending or {}).get("reasks") or 0) else "core.resume", lang)


_HOLDING_SLOT = re.compile(r"^(name|(acct|dc|fd|loan|cc)\.\d+\.[a-z0-9_]+)$")


def _without_values(sentence: str) -> str:
    """A reply as the next turns' model reads it: the slots it wrote, never what they held. A slot that only lived for
    that turn (one transaction) becomes "(value)", so it is not used again."""
    return re.sub(r"\{([^{}]*)\}", lambda m: m.group(0) if _HOLDING_SLOT.match(m.group(1)) else "(value)", sentence).strip()


def _no_digits(text: str) -> str:
    """Code's own line for the next turns' model: which card or date it named stays with code."""
    return re.sub(r"₹?\s?\d[\d,.]*\d|\d", "••", text)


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
                                      "cache_write_tokens", "completion_tokens", "hedged", "hedge_winner")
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
