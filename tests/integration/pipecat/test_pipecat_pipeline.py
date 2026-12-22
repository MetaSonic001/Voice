"""The real Pipecat pipeline, offline: the same call behaviours the built-in engine is tested for
(tests/test_voice_session.py), with fake speech and a fake brain.

'Speech' is a loud tone and the VAD is a loudness stand-in, so these tests check *our* behaviour on top of Pipecat
(turns, barge-in decisions, keypad, hold, desk, reprompts), not Silero or Smart Turn. bench/ measures those on real
recorded speech. Each test plays audio in real time, so the file takes about a minute.
"""

import asyncio

from pipecat_agent.config import load
from pipecat_agent.testing import FakeLink, LoudnessVAD, PipecatHarness, silence, tone

Q = "What is the minimum balance for a savings account?"
LONG = ["The minimum balance is ten thousand rupees for urban branches and five thousand for semi urban ones."] * 3


class Script:
    """What the caller says, by time on the bench clock: [(start_s, end_s, text)]."""

    def __init__(self):
        self.lines: list[tuple[float, float, str]] = []

    def say(self, h: PipecatHarness, ms: int, text: str):
        start = h.clock()
        self.lines.append((start, start + ms / 1000, text))
        return h.feed(tone(ms))

    def __call__(self, start: float, end: float) -> str:
        return " ".join(t for a, b, t in self.lines if a < end + 0.05 and b > start - 0.05)


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 90))


def settings(**kw):
    return load(**{"turn_mode": "silence", "barge_in": "classify", "noise_filter": "none", "no_input_s": 30.0, **kw})


async def _harness(link=None, **kw):
    script = Script()
    h = PipecatHarness(settings(**kw), link=link, oracle=script, vad=LoudnessVAD.make())
    await h.start()
    return h, script


def test_a_question_is_answered_and_timed():
    async def go():
        h, script = await _harness()
        await h.quiet(200)
        await script.say(h, 1000, Q)
        await h.quiet(2500)
        await h.stop()
        assert h.link.questions == [Q]
        assert h.link.prepared == [Q]  # read during the end-of-turn wait: the same words the turn then sent
        assert h.played_seconds() > 0.2
        t = h.link.timings[0]
        assert t["engine"] == "pipecat" and 600 <= t["endpoint_ms"] <= 1100 and t["voice_to_voice_ms"] > 0
        assert h.link.caller_bytes > 16000 * 2  # caller audio went to the brain (recording)
        assert h.link.agent_bytes > 0  # and what was played, aligned at playback time

    run(go())


def test_backchannel_while_agent_talks_does_not_interrupt():
    async def go():
        h, script = await _harness(FakeLink({Q: LONG}))
        await script.say(h, 900, Q)
        await h.quiet(1500)  # the agent is talking now
        await script.say(h, 400, "haan")
        await h.quiet(4500)
        await h.stop()
        assert h.link.questions == [Q]  # "haan" was not a new question
        checks = [m for m in h.messages if m["type"] == "barge_in_check"]
        assert checks and checks[0]["verdict"] == "backchannel"
        assert "interrupted" not in h.kinds()

    run(go())


def test_real_interruption_stops_the_agent_and_is_answered():
    async def go():
        h, script = await _harness(FakeLink({Q: LONG}))
        await script.say(h, 900, Q)
        await h.quiet(1500)
        await script.say(h, 900, "ruko, what about senior citizens?")
        await h.quiet(2500)
        await h.stop()
        assert "interrupted" in h.kinds()
        assert h.link.questions[-1].endswith("what about senior citizens?")
        assert h.link.cancelled  # the brain's turn for the old answer was stopped
        assert h.played_seconds() < len(" ".join(LONG).split()) * 0.1  # the long answer was cut short
        # the cut-off reply still reports how fast it started (call 734c0db0: interrupted turns had no first audio)
        assert any(t.get("interrupted") and isinstance(t.get("first_audio_ms"), int) for t in h.link.timings)

    run(go())


def test_unfinished_sentence_waits_for_the_rest():
    async def go():
        h, script = await _harness(turn_completion="off")
        await script.say(h, 900, "I want to know about FD rates and")
        await h.quiet(1300)  # a pause longer than the normal end of turn
        await script.say(h, 700, "for senior citizens too")
        await h.quiet(2500)
        await h.stop()
        assert h.link.questions == ["I want to know about FD rates and for senior citizens too"]
        assert "waiting_for_more" in h.kinds()
        # read early while it waited, dropped when the caller went on, then the whole turn read early again
        assert h.link.prepared[0] == "I want to know about FD rates and" and "" in h.link.prepared
        assert h.link.prepared[-1] == h.link.questions[0]

        assert h.link.timings[-1].get("held") == "continued"  # the wait was worth it

    run(go())


def test_an_unfinished_sentence_with_nothing_after_it_is_recorded_as_a_wasted_wait():
    async def go():
        h, script = await _harness(turn_completion="off")
        await script.say(h, 900, "I want to know about FD rates and")
        await h.quiet(4000)  # the caller says nothing more
        await h.stop()
        assert h.link.questions == ["I want to know about FD rates and"]
        assert h.link.timings[-1].get("held") == "timeout"
        assert -60 < h.link.timings[-1]["speech_dbfs"] <= h.link.timings[-1]["speech_peak_dbfs"] <= 0  # loudness recorded

    run(go())


def test_noise_is_ignored():
    async def go():
        h, script = await _harness()
        await script.say(h, 500, "")  # loud, but the recogniser hears nothing
        await h.quiet(2000)
        await h.stop()
        assert h.link.questions == []
        assert any(m.get("reason") == "noise" for m in h.messages)

    run(go())


def test_keypad_code_goes_to_the_brain_and_the_waiting_question_is_answered():
    async def go():
        from pipecat.frames.frames import InputTransportMessageFrame

        h, script = await _harness()
        await h.transport.input().push_frame(InputTransportMessageFrame(message={"type": "otp", "code": "123456"}))
        await h.quiet(2500)
        await h.stop()
        assert h.link.codes == ["123456"]
        assert h.link.questions == ["What is my balance?"]  # the pending question, right after "you are verified"
        assert not any("123456" in str(m) for m in h.messages if m["type"] != "auth")

    run(go())


def test_silence_reprompts_then_says_goodbye():
    async def go():
        h, script = await _harness(no_input_s=1.0)
        await h.quiet(5000)
        spoken = list(h.tts.spoken)
        await h.stop()
        assert "phrase reprompt" in spoken and "phrase goodbye" in spoken
        assert h.turn_taker.end_reason == "no_input"

    run(go())


def test_transfer_plays_hold_music_and_the_desk_person_is_heard():
    async def go():
        link = FakeLink({"connect me to a person": ["Connecting you to the fraud team."]})
        link.handoff_after.add("connect me to a person")
        h, script = await _harness(link)
        await script.say(h, 900, "connect me to a person")
        await h.quiet(2500)
        assert h.turn_taker.mode == "hold" and h.mixer.hold
        before = h.played_seconds()
        await h.quiet(1000)
        assert h.played_seconds() > before + 0.5  # hold music is playing
        await h.turn_taker.agent_joined({"agent": "Asha"})
        h.mixer.feed_desk(tone(500, freq=600, amplitude=4000))
        await h.quiet(1000)
        await h.stop()
        assert h.turn_taker.mode == "human" and not h.mixer.hold
        assert any(m.get("status") == "active" for m in h.messages if m["type"] == "handoff")

    run(go())


def test_pipecat_mode_stops_on_any_speech():
    """PIPECAT_BARGE_IN=pipecat: Pipecat's own behaviour, for comparison. Even "haan" stops the agent."""
    async def go():
        h, script = await _harness(FakeLink({Q: LONG}), barge_in="pipecat")
        await script.say(h, 900, Q)
        await h.quiet(1500)
        await script.say(h, 400, "haan")
        await h.quiet(2000)
        await h.stop()
        assert h.played_seconds() < len(" ".join(LONG).split()) * 0.1

    run(go())


# ───────── TURN_COMPLETION=llm: the brain's understanding says whether the caller finished ─────────
# A long silence timeout stands in for Smart Turn holding a turn open ("not finished", then its fallback).

def test_ai_says_finished_so_the_reply_does_not_wait_for_the_fallback():
    async def go():
        link = FakeLink(think_s=0.3)
        link.complete = {Q}
        h, script = await _harness(link=link, turn_completion="llm", end_silence_ms=4000)
        await script.say(h, 1000, Q)
        await h.quiet(2000)  # half the 4 s fallback
        assert h.link.questions == [Q]  # the turn ended on the AI's verdict, not the fallback
        await h.quiet(500)
        await h.stop()
        assert h.link.turn_timings[0].get("ended_by") == "ai"

    run(go())


def test_ai_says_unfinished_so_the_next_words_join_the_turn():
    async def go():
        link = FakeLink(think_s=0.2)
        link.incomplete = {"I want to know about"}
        h, script = await _harness(link=link, turn_completion="llm")
        await script.say(h, 800, "I want to know about")
        await h.quiet(1400)  # the turn ended; the AI heard it was unfinished, nothing was said
        await script.say(h, 800, "FD rates for senior citizens")
        await h.quiet(2500)
        await h.stop()
        assert h.link.questions == ["I want to know about", "I want to know about FD rates for senior citizens"]
        assert h.played_seconds() < 3  # one answer only, to the whole sentence
        assert h.link.turn_timings[-1].get("held") == "continued"

    run(go())


def test_ai_says_unfinished_but_nothing_more_comes_so_it_is_answered():
    async def go():
        link = FakeLink(think_s=0.2)
        link.incomplete = {"I want to know about"}
        h, script = await _harness(link=link, turn_completion="llm")
        await script.say(h, 800, "I want to know about")
        await h.quiet(4500)
        await h.stop()
        assert h.link.questions == ["I want to know about", "I want to know about"]
        assert h.link.turn_timings[-1].get("turn_final") is True  # the brain answers what was said
        assert h.link.turn_timings[-1].get("held") == "timeout"

    run(go())


def test_the_word_rule_still_works_when_the_ai_check_is_off():
    async def go():
        h, script = await _harness(turn_completion="off")  # the word rule: only with the brain's check off
        await script.say(h, 900, "I want to know about FD rates and")
        await h.quiet(1300)
        await script.say(h, 700, "for senior citizens too")
        await h.quiet(2500)
        await h.stop()
        assert h.link.questions == ["I want to know about FD rates and for senior citizens too"]

    run(go())


def test_by_default_a_slow_caller_cut_off_with_a_full_stop_is_waited_for():
    """Call eacbecae, 22 Dec: "Um. I want to." was answered before the caller finished. No setting: the defaults."""
    async def go():
        h, script = await _harness()
        await script.say(h, 900, "Um. I want to.")
        await h.quiet(1300)
        assert h.link.questions == []  # nothing sent to the brain yet
        await script.say(h, 700, "know about home loans.")
        await h.quiet(2500)
        await h.stop()
        assert h.link.questions == ["Um. I want to. know about home loans."]

    run(go())


def test_smart_turn_decisions_are_recorded_for_the_turn_timings():
    """What Smart Turn decided (verdict, how sure, model time) and whether its silence fallback ended the turn."""
    from types import SimpleNamespace

    from pipecat_agent.pipeline import watch_turns

    class FakeAnalyzer:
        def __init__(self):
            self.states = ["INCOMPLETE", "INCOMPLETE", "COMPLETE"]

        async def analyze_end_of_turn(self):
            return SimpleNamespace(name="INCOMPLETE"), SimpleNamespace(probability=0.21, e2e_processing_time_ms=34.0)

        def append_audio(self, buffer, is_speech):
            return SimpleNamespace(name=self.states.pop(0))

    analyzer = FakeAnalyzer()
    info = watch_turns(analyzer)
    run(analyzer.analyze_end_of_turn())
    assert info["verdict"] == "incomplete" and info["prob"] == 0.21 and info["model_ms"] == 34.0
    assert "fallback_at" not in info
    for _ in range(3):
        analyzer.append_audio(b"", False)
    assert info["fallback_at"] >= info["verdict_at"]  # the silence fallback ended the turn after the verdict

    # Pipecat then calls analyze once more with no model run (13 Dec: this overwrote the verdict and hid the fallback)
    async def after_fallback():
        return SimpleNamespace(name="COMPLETE"), None

    analyzer.analyze_end_of_turn = after_fallback
    info = watch_turns(analyzer)
    info.update(verdict="incomplete", prob=0.21, verdict_at=1.0, fallback_at=2.0)
    run(analyzer.analyze_end_of_turn())
    assert info["verdict"] == "incomplete" and info["prob"] == 0.21 and info["fallback_at"] == 2.0
