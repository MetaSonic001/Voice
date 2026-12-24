"""Vaani engine (brain/app/agent): the pieces code decides, without a database or an LLM. Each department's own
pieces: tests/unit/brain/departments/."""

from datetime import date

import pytest

from app.agent import policy
from app.agent.checks import Checker
from app.agent.memory import MAX_LEDGER, AgentMemory, Task
from app.agent.protocol import Header, OutputReader
from app.agent.search import worth_searching
from app.agent.slots import Slots, holdings
from app.config import Settings
from app.domain import Account, Customer, FixedDeposit

pytestmark = [pytest.mark.unit, pytest.mark.brain]


def _read(chunks: list[str]):
    r = OutputReader()
    items = [i for c in chunks for i in r.feed(c)] + r.flush()
    header = next(v for k, v in items if k == "header")
    return header, "".join(v for k, v in items if k == "text")


# ── the output format ──

def test_header_then_words_even_when_split_mid_line():
    header, text = _read(["@de", "pt acc", "ounts\n@lang hi\n@do transactions {\"count\"", ": 3}\nएक पल", " रुकिए।"])
    assert (header.department, header.language, header.capability, header.args) == ("accounts", "hi", "transactions",
                                                                                     {"count": 3})
    assert text == "एक पल रुकिए।"


def test_no_header_means_no_department():
    header, text = _read(["Hello, how can I help?"])
    assert header.department == "" and text == "Hello, how can I help?"


def test_other_department_and_bad_arguments():
    header, _ = _read(["@dept fraud\n@do kb_search {not json}\nok"])
    assert header.department == "fraud" and header.bad_args


def test_words_on_the_same_line_as_the_arguments_are_the_bridge_line():
    header, text = _read(['@dept accounts\n@lang en\n@do transactions {"count": 3, "channel": "upi"} Let me check those.'])
    assert header.capability == "transactions" and header.args == {"count": 3, "channel": "upi"} and not header.bad_args
    assert text == "Let me check those."
    header, text = _read(["@do verify Sure, one quick check.\n"])
    assert header.capability == "verify" and header.args == {} and text.strip() == "Sure, one quick check."


def test_a_header_line_without_newline_at_the_end():
    header, text = _read(["@dept general\n@lang en"])
    assert header.language == "en" and text == ""


# ── policy ──

S = Settings(agent_disabled="transactions,fraud")


def _h(chunks):
    return _read(chunks)[0]


@pytest.mark.parametrize("chunks,verified,action", [
    (["@dept deposits\nThe rate is..."], False, "answer"),
    (["@dept fraud\n"], True, "handover"),  # switched off in S
    (["@dept products\nno such department"], True, "answer"),
    (["@dept complaints\n@do report_problem {}\n"], True, "run"),
    (["\nno header at all"], True, "answer"),
    (["@dept deposits\n@do verify {}\nSure."], False, "verify"),
    (["@dept deposits\n@do verify {}\nSure."], True, "answer"),
    (["@dept deposits\n@do transactions {}\nOne moment."], True, "refuse"),  # switched off in S
    (["@dept loans\n@do launch_rocket {}\n"], True, "refuse"),
    (["@dept deposits\n@do kb_search {\"query\": \"fd rates\"}\n"], False, "run"),
    (["@dept loans\n@lang en\n@cannot\n"], False, "refuse"),
    (["@dept deposits\n@cannot\n@do kb_search {\"query\": \"locker\"}\n"], False, "run"),  # a search first
    (["@dept cards\n@do card_action {\"type\": \"block\"}\n"], False, "verify"),  # an action needs the keypad first
    (["@dept cards\n@do card_action {\"type\": \"block\"}\n"], True, "run"),
])
def test_code_decides(chunks, verified, action):
    assert policy.decide(_h(chunks), verified, S).action == action


def test_own_data_capability_needs_verification():
    assert policy.decide(_h(["@dept deposits\n@do transactions {}\n"]), False, Settings()).action == "verify"


def test_a_capability_runs_only_in_a_department_that_lists_it():
    """Filed under the wrong department, a capability another department owns is re-filed there (and traced)."""
    d = policy.decide(_h(["@dept general\n@do card_action {\"type\": \"block\"}\n"]), True, Settings())
    assert (d.action, d.department, d.reason) == ("run", "cards", "refiled from general")
    d = policy.decide(_h(["@dept loans\n@do transactions {}\n"]), True, Settings())
    assert (d.action, d.department) == ("run", "deposits")
    # Groq, 21 Dec: "Mera account balance kitna hai?" filed under general; general holds no own data
    d = policy.decide(_h(["@dept general\n@do verify {}\nOne check first."]), False, Settings())
    assert (d.action, d.department) == ("verify", "deposits")


def test_kill_switch_per_department_or_capability():
    off = Settings(agent_disabled="cards")
    assert policy.decide(_h(["@dept cards\nLounge access is..."]), True, off).action == "handover"
    assert policy.decide(_h(["@dept general\n@do card_action {}\n"]), True, off).action == "handover"  # no re-filing into it
    assert "cards" not in policy.enabled(off)
    only_action = Settings(agent_disabled="card_action")
    assert policy.decide(_h(["@dept cards\nLounge access is..."]), True, only_action).action == "answer"
    assert policy.decide(_h(["@dept cards\n@do card_action {}\n"]), True, only_action).action == "refuse"


@pytest.mark.parametrize("words, what", [
    ("someone took money from my account without my permission", "unrecognised_debit"), ("my card is lost", "lost_card"),
    ("maine apna OTP kisi ko bata diya", "otp_shared"),
    ("mera card kahin gir gaya hai", "lost_card"), ("card mil nahi raha", "lost_card"), ("I can't find my credit card", "lost_card"),
    ("what is the FD rate for 2 years", ""), ("how do I block my card if I lose it?", ""), ("what happens if I lose my card", ""),
    ("please connect me to your fraud team", ""), ("block my card", ""), ("mera naya card abhi tak mila nahi", ""), ("OTP nahi mil raha", ""),
    ("I found my lost card, please unblock it", ""), ("what are the charges for replacing a lost card", ""),
    ("Paise kat gaye mere account se, balance check karo", ""),
])
def test_a_report_the_bank_cannot_miss_starts_the_fraud_steps_whatever_the_model_filed(words, what):
    header = Header(department="deposits")  # the model took it for a plain question
    policy.reroute(header, words, Settings())
    assert (header.capability, header.args.get("what", "")) == (("report_fraud", what) if what else ("", ""))
    if what:
        assert policy.decide(header, True, Settings()).department == "fraud"


def test_the_safety_net_keeps_the_details_the_model_heard():
    header = Header(department="fraud", capability="report_fraud", args={"what": "lost_card", "card": "credit"})
    assert policy.reroute(header, "I lost my credit card", Settings()) == "" and header.args["card"] == "credit"


def test_with_the_fraud_department_switched_off_a_person_takes_it():
    off = Settings(agent_disabled="fraud")
    header = Header(department="deposits")
    policy.reroute(header, "I lost my card", off)
    assert policy.decide(header, True, off).action == "handover"


# ── search gate ──

@pytest.mark.parametrize("text,expected", [("yes", False), ("haan theek hai", False), ("1 2 3 4 5 6", False),
                                           ("what is the minimum balance for savings", True),
                                           ("FD ka rate kya hai", True)])
def test_search_gate(text, expected):
    assert worth_searching(text) is expected


# ── slots ──

def _customer():
    acct = Account(number="1234567890001234", type="Digital", balance=946213.0, amb_required=10000, amb_this_month=5000)
    fd = FixedDeposit(number="FD0000004321", principal=200000, rate=7.25, opened_on=date(2026, 1, 1), tenure_months=24,
                      maturity_date=date(2028, 1, 1), maturity_amount=231000, payout="cumulative", auto_renew=True,
                      status="active")
    return Customer(cif="C1", name="Ravi Kumar", mobile="9000000101", accounts=[acct], fds=[fd])


def test_index_has_no_values_and_slots_fill_from_code():
    s = holdings(_customer(), date(2026, 12, 20))
    index = "\n".join(s.index)
    assert "946" not in index and "Ravi" not in index and "1234" not in index and "7.25" not in index
    assert "below minimum average balance this month: yes" in index
    text, used = s.fill("Your account ending {acct.1.last4} has {acct.1.balance}, and your FD earns {fd.1.rate}.", "en")
    assert text == "Your account ending 1234 has ₹9,46,213, and your FD earns 7.25%." and len(used) == 3


def test_unknown_slot_is_not_guessed():
    with pytest.raises(KeyError):
        Slots().fill("Your balance is {acct.1.balance}.", "en")


# ── checks ──

def test_checks_drop_invented_figures_and_unknown_slots():
    slots = holdings(_customer(), date(2026, 12, 20))
    c = Checker(slots, "Senior citizens get 0.50% more on FDs.\n" + "\n".join(slots.index))
    assert c.sentence("Senior citizens get 0.50% more.") == "Senior citizens get 0.50% more."
    assert c.sentence("The rate is 8.10% for you.") is None  # 8.10 was never given
    assert c.sentence("Your balance is {acct.1.balance}.") == "Your balance is ₹9,46,213."  # a slot value: trusted
    assert c.sentence("Your loan EMI is {loan.1.emi}.") is None  # no such holding
    assert [d["why"] for d in c.dropped] == ["figure", "slot"]


# ── memory ──

def test_memory_round_trip_ledger_and_tasks():
    m = AgentMemory(turn=1)
    m.tasks.append(Task("transactions", {"count": 5}, "waiting_code", 1))
    m.note("accounts", "show me my last five transactions please on the savings account now", "security check")
    again = AgentMemory.from_dict(m.to_dict())
    assert again.tasks[0].status == "waiting_code" and again.ledger[0].startswith("T1 accounts: show me")
    assert "..." in again.ledger[0] and "transactions (waiting_code)" in again.view()
    for i in range(MAX_LEDGER + 5):
        again.note("products", f"q{i}", "answered")
    assert len(again.ledger) == MAX_LEDGER
    assert again.take_waiting().args == {"count": 5} and again.tasks == [] and again.take_waiting() is None


def test_passages_go_to_the_model_whole_with_their_source():
    """Office A2 (20 Dec): passages cut at 900 characters lost the 2-year row of the rate card."""
    from app.agent.prompt import passages_text
    from app.domain import Hit

    table = "Tenure | General | Senior\n" + "\n".join(f"{m} months | 7.{m:02d}% | 7.{m + 50:02d}%" for m in range(1, 40))
    hit = Hit(chunk_id="c", section_path="FD > Rates", document_id="d", document_title="Rates", version_id="v",
              version_no=1, text=table)
    text = passages_text([hit])
    assert "39 months | 7.39% | 7.89%" in text and len(table) > 900 and text.startswith("Passages:\n[1] FD > Rates (")


@pytest.mark.parametrize("sentence,bridge", [
    ("Let me check the specific document list for home loans.", True), ("I'll look that up for you.", True),
    ("One moment please.", True), ("Let me explain the two options.", False), ("The rate is 7.50%.", False),
])
def test_a_bridge_line_is_recognised(sentence, bridge):
    from app.agent.checks import is_bridge

    assert is_bridge(sentence) is bridge


@pytest.mark.parametrize("question,own", [
    ("What is my account balance?", True), ("Show me my last three transactions", True),
    ("Mera balance kitna hai", True), ("What is the FD rate for 2 years?", False), ("my FD rate as a senior", False),
])
def test_own_data_questions_skip_the_search_wait(question, own):
    from app.agent.search import about_own_data

    assert about_own_data(question) is own


# ── the second search (office A2, 21 Dec: an embedding queued behind the first; keyword search only) ──

class _Early:
    text = "fd rate for senior citizens for 2 years"

    def covers(self, query):
        return query == self.text

    async def result(self):
        return []


class _Retriever:
    def __init__(self, slow=()):
        self.searches, self.keywords, self.slow = [], [], slow

    async def search(self, dense_query, keyword_query, timings):
        self.searches.append((dense_query, keyword_query))
        if dense_query in self.slow:
            timings["dense_timeout"] = True
        return [], []

    def keyword(self, query, k):
        self.keywords.append(query)
        return []


def _ctx(timings, slow=()):
    from types import SimpleNamespace

    return SimpleNamespace(early_search=_Early(), retriever=_Retriever(slow), timings=timings,
                           settings=SimpleNamespace(keyword_k=30, rerank_candidates=16))


def test_kb_search_uses_the_models_words_for_meaning_and_keywords():
    """23 Dec: with the caller's vector the second search found 4 of 10 of what the first had missed; now 10 of 10."""
    import asyncio

    from app.departments.common import _search

    ctx, words = _ctx({}), "senior citizen fixed deposit interest rate 2 years"
    _, timings = asyncio.run(_search(ctx, words))
    assert ctx.retriever.searches == [(words, words)]
    assert timings is not ctx.timings  # its own timings: an early timeout can't mark this search


def test_kb_search_falls_back_to_the_callers_vector_when_its_own_is_slow():
    import asyncio

    from app.departments.common import _search

    words = "senior citizen fixed deposit interest rate"
    ctx = _ctx({}, slow=(words,))
    _, timings = asyncio.run(_search(ctx, words))
    assert ctx.retriever.searches == [(words, words), (_Early.text, words)] and not timings.get("dense_timeout")


def test_kb_search_after_a_vector_timeout_uses_keywords_only():
    import asyncio

    from app.departments.common import _search

    ctx = _ctx({"dense_timeout": True})
    _, timings = asyncio.run(_search(ctx, "senior citizen fd rate"))
    assert ctx.retriever.searches == [] and ctx.retriever.keywords == ["senior citizen fd rate"]
    assert timings["dense_timeout"] is True


@pytest.mark.parametrize("words,why", [("Thank you so much", "small talk"), ("ok bye", "small talk"),
                                       ("so, you know,", "small talk"), ("can you repeat that", "small talk"),
                                       ("What is the FD rate for 2 years?", "")])
def test_small_talk_needs_no_model(words, why):
    assert policy.answered_in_code(words) == why


# ── the task stack: a guarded question the caller left is parked and asked again (ADR 0041) ──

UNBLOCK = {"kind": "action", "plan": {"action": "unblock"}}


def test_parked_requests_come_back_last_in_first_out_and_go_stale():
    m = AgentMemory(turn=1)
    m.park("cards request", UNBLOCK, "Shall I unblock your debit card ending 4455?")
    m.turn = 2
    m.park("cards request", {"kind": "block_type", "req": {"type": "block"}}, "Temporarily or permanently?")
    again = AgentMemory.from_dict(m.to_dict())
    assert again.unpark().question == "Temporarily or permanently?"
    assert again.unpark().pending == UNBLOCK and again.unpark() is None
    stale = AgentMemory(turn=1)
    stale.park("cards request", UNBLOCK, "Shall I?")
    stale.turn = 9
    assert stale.unpark() is None and not stale.tasks


def test_the_callers_requests_are_asked_again_our_offers_are_not():
    from app.services.open_questions import KINDS, asks_again, department

    assert {k for k in KINDS if asks_again({"kind": k})} == {"action", "action_target", "block_type", "fraud_pick",
                                                             "fraud_followup", "ticket"}
    assert not asks_again(None) and not asks_again({"kind": "flow_ask"}) and department({"kind": "flow_ask"}) == ""
    assert department({"kind": "action"}) == "cards" and department(LOST) == "fraud" and department({"kind": "ticket"}) == "general"


# ── the prompt's cached part never changes between turns or callers (Bedrock caches an identical prefix) ──

def test_the_system_message_is_identical_for_every_turn():
    from app.agent import prompt

    a = prompt.messages("What is the FD rate?", AgentMemory(turn=1), False, None, [], [])
    b = prompt.messages("Mera balance kitna hai?", AgentMemory(turn=7, department="cards", language="hinglish"), True,
                        Slots(index=["acct.1: savings"]), [], [{"question": "hi", "answer": "hello"}])
    assert a[0] == b[0] and a[0]["role"] == "system"
    assert len(a[0]["content"]) > 4500  # well past Bedrock's 1,024-token minimum for caching


# ── the early search can start during the end-of-turn wait and be adopted by the turn ──

def test_a_search_started_before_the_turn_hands_its_timings_to_the_turn():
    import asyncio

    from app.agent.search import EarlySearch

    class Retriever:
        async def search(self, text, query, timings):
            timings["embed_ms"] = 12
            return ["hit"], {}

    async def run():
        early = EarlySearch(Retriever(), "what is the fd rate", None)  # prepared: nobody's timings yet
        await asyncio.sleep(0)
        turn: dict = {}
        early.adopt(turn)
        assert await early.wait(1) == ["hit"]
        return turn

    turn = asyncio.run(run())
    assert turn["embed_ms"] == 12 and "search_head_start_ms" in turn


def test_call_metrics_count_the_agents_tokens():
    from app.services.call_metrics import turn_metrics

    m = turn_metrics({"vaani_llm": [{"prompt_tokens": 3000, "cache_read_tokens": 2048, "completion_tokens": 40},
                                    {"prompt_tokens": 3200, "cache_read_tokens": 3072, "completion_tokens": 30,
                                     "hedged": True}]})
    assert m["tokens"]["agent"] == {"prompt_tokens": 6200, "completion_tokens": 70, "cache_read_tokens": 5120}
    assert m["hedged"] == 1


def test_the_turn_adopts_the_search_and_pii_check_started_during_the_end_of_turn_wait():
    """Issue 2 (21 Dec): Vaani starts both while Smart Turn decides the caller has finished; a turn with the same
    words adopts them, a turn with other words starts again."""
    import asyncio

    from app.services.conversation import Conversation

    class Agent:
        def __init__(self):
            self.started = []

        def early_search(self, raw, timings):
            from app.agent.search import EarlySearch

            class R:
                async def search(self, text, query, t):
                    return [text], {}
            self.started.append(raw)
            return EarlySearch(R(), raw, timings)

    class Masker:
        def mask(self, raw, speech):
            return raw.replace("Ravi", "[NAME]")

    async def run():
        c = object.__new__(Conversation)
        c.agent, c.masker, c._prepared = Agent(), Masker(), {}
        await c.prepare("my name is Ravi, what is the FD rate", "s1")
        timings: dict = {}
        early, masked = c._take_prepared("s1", "my name is Ravi, what is the FD rate", timings, True)
        assert timings["prepared"] and await masked == "my name is [NAME], what is the FD rate"
        assert await early.result() == ["my name is Ravi, what is the FD rate"]
        await c.prepare("what is the FD rate", "s1")
        other, masked = c._take_prepared("s1", "what is the FD rate for 2 years", {}, True)
        assert masked is None and c.agent.started[-1] == "what is the FD rate for 2 years"
        other.cancel()

    asyncio.run(run())



def test_resume_is_the_engines_own_step_and_parked_requests_show_without_their_words():
    from app.agent import policy
    from app.agent.protocol import Header

    d = policy.decide(Header(department="deposits", capability="resume"), True, Settings())
    assert d.action == "resume" and d.department == "deposits"
    m = AgentMemory(turn=2)
    m.park("cards request", {"kind": "action"}, "Shall I block your debit card ending 4455?")
    assert "Parked" in m.view() and "4455" not in m.view()


@pytest.mark.parametrize("words,greeting", [("Hello", True), ("hi there", True), ("namaste ji", True),
                                            ("Hi, FD rate?", False), ("hello what is the fd rate", False)])
def test_only_a_plain_greeting_stays_with_code(words, greeting):
    assert (policy.answered_in_code(words) == "small talk") is greeting


def test_a_let_me_check_line_with_words_in_between_is_a_bridge_but_an_answer_is_not():
    from app.agent.checks import is_bridge
    assert is_bridge("मैं आपके सेविंग्स अकाउंट के प्रकार और शाखा के स्थान के अनुसार सही जानकारी देखती हूँ।")  # office B2, 23 Dec
    assert is_bridge("Main aapke account ki details check karti hoon.")
    assert not is_bridge("न्यूनतम बैलेंस आपके अकाउंट के प्रकार पर निर्भर करता है।")
    assert not is_bridge("Minimum FD tenure 7 din hai.")


@pytest.mark.parametrize("words, declined", [
    ("No, leave it. What is my balance in both accounts?", True),
    ("no leave it what is my balance", True),  # speech-to-text without punctuation
    ("No. How much is my balance?", True),
    ("Don't block it. What is the FD rate?", True),
    ("nahi rehne do, mera balance kitna hai?", True),
    ("नहीं, रहने दीजिए। मेरा बैलेंस कितना है?", True),
    ("No, leave the card as it is", True),
    ("What is the gold loan fee?", False),
    ("No idea, what is a temporary block?", False),
    ("जी। अस्थायी ब्लॉक क्या होता है?", False),
    ("Ok. What does temporary mean?", False),
    ("yes", False),
])
def test_a_no_is_heard_even_with_a_question_after_it(words, declined):
    from app.services.confirm import declines

    assert declines(words) is declined


def test_nothing_written_is_told_apart_from_a_forgotten_department():
    assert _read([""])[0].empty and not _read(["Hello there."])[0].empty and not _read(["@do resume\n"])[0].empty


def test_the_model_is_told_the_language_code_decided():
    from app.agent.prompt import language_line
    from app.services.language import clear_language

    assert clear_language("सेविंग्स अकाउंट में मिनिमम बैलेंस कितना रखना होता है?", "en") == "hi"
    assert clear_language("Mera balance kitna hai?", "en") == "hinglish"
    assert clear_language("What is my balance?", "hi") == "en"
    assert clear_language("मेरा balance", "en") == ""  # half and half: the model's own reading, as before
    assert "Devanagari" in language_line("hi") and language_line("") == ""
    assert not any(c.isdigit() for lang in ("en", "hi", "hinglish") for c in language_line(lang))  # a figure here gets copied


def test_an_english_let_me_check_line_in_a_hindi_reply_is_said_in_hindi():
    from types import SimpleNamespace

    from app.agent.checks import Checker
    from app.agent.memory import AgentMemory
    from app.agent.policy import Decision
    from app.agent.slots import Slots
    from app.agent.turn import _Run

    turn = SimpleNamespace(question="", data={}, history=[], timings={})
    run = _Run(turn, AgentMemory(language="hi"), Slots(), [], SimpleNamespace(s=None))
    run.checker, run.decision = Checker(Slots(), "", "hi"), Decision("run", "", "deposits")
    assert "एक पल" in run._say("Let me check the minimum balance for you.").text
    run.second_from = 1  # the second call can run nothing: held back, in any language
    assert run._say("Let me check the minimum balance for you.") is None


def test_two_accounts_ask_for_last_four_digits_with_each_figure():
    from app.agent.prompt import _several
    from app.agent.slots import Slots

    assert "{acct.2.last4}" in _several(Slots(values={"acct.1.last4": "1", "acct.2.last4": "2"}))
    assert _several(Slots(values={"acct.1.last4": "1"})) == ""


# ── a lost card is never forgotten (call d53a29cd, 22 Dec) ──

LOST = {"kind": "action_target", "req": {"type": "block"}, "then": {"kind": "fraud_followup", "lost": True}}


def test_a_parked_lost_card_never_goes_stale_and_is_asked_first():
    mem = AgentMemory(turn=1)
    mem.park("cards request", LOST, "Which card?")
    for turn in range(2, 12):
        mem.turn = turn
        mem.park("cards request", {"kind": "action"}, f"other {turn}")
    mem = AgentMemory.from_dict(mem.to_dict())  # as it is saved between turns
    assert mem.unpark().question == "Which card?"
    assert mem.unpark().question == "other 11"


def test_only_one_lost_card_is_kept_the_newest():
    mem = AgentMemory(turn=1)
    mem.park("cards request", LOST, "Which card?")
    mem.park("cards request", LOST | {"kind": "action"}, "Shall I block 6712?")
    assert [t.question for t in mem.tasks] == ["Shall I block 6712?"]
    assert mem.unpark().question == "Shall I block 6712?" and mem.tasks == []


@pytest.mark.parametrize("text", [
    "अच्छा, actually मेरा credit card खो गया है। क्या आप मुझे मदद कर सकते हो?", "मेरा card गुम हो गया", "मेरा debit card कहीं गिर गया",
    "मेरा card नहीं मिल रहा है", "मेरा कार्ड खो गया है", "मेरा wallet खो गया", "I lost my card", "mera card kho gaya hai"])
def test_a_lost_card_is_caught_in_code_in_mixed_script(text):
    from app.agent.departments import screened

    assert screened(text) == ("report_fraud", {"what": "lost_card"})


@pytest.mark.parametrize("text", [
    "मुझे loan चाहिए, क्या आप loan दे सकते हो?", "मुझे credit card चाहिए", "card से payment नहीं हुआ", "मेरा card अभी तक नहीं मिला",
    "मुझे खाता खोलना है", "credit card का bill कितना है?"])
def test_other_card_sentences_are_not_a_lost_card(text):
    from app.agent.departments import screened

    assert screened(text) is None


# ── what the model says a reply means (ADR 0043) ──

def test_reply_also_and_covers_are_read_from_the_header():
    header, text = _read(['@dept cards\n@lang en\n@reply cho', 'ose {"option": 2}\n@also {"label": "your balance", "ask": "What is '
                          'my balance?"}\n@covers 1, 3\nSure.'])
    assert (header.reply, header.reply_args, header.covers) == ("choose", {"option": 2}, [1, 3])
    assert header.also == [{"label": "your balance", "ask": "What is my balance?", "problem": ""}] and text == "Sure."


@pytest.mark.parametrize("line, reply", [("@reply maybe", ""), ("@reply", ""), ("@reply YES.", "yes"),
                                         ('@reply choose {"option": ', "choose"), ("@reply choose [1]", "choose")])
def test_a_broken_reply_line_is_never_more_than_a_reading(line, reply):
    header, text = _read([f"@dept cards\n{line}\nHello."])
    assert header.reply == reply and header.reply_args == {} and text == "Hello."


@pytest.mark.parametrize("text", ["no", "No thank you.", "nahi ji", "नहीं", "leave it", "don't do it"])
def test_plain_no(text):
    from app.services.confirm import plain_no
    assert plain_no(text)


@pytest.mark.parametrize("text", ["", "no, the other one", "nahi, mujhe block nahi karna hai", "no?", "yes", "no problem",
                                  "that", "please"])
def test_not_only_a_no(text):
    from app.services.confirm import plain_no
    assert not plain_no(text)


@pytest.mark.parametrize("text, call, expected", [
    ("personal loan", "hi", "hi"), ("Personal loan.", "hinglish", "hinglish"), ("credit card", "hi", "hi"),
    ("permanent", "hi", "hi"), ("personal loan", "en", "en"),
    ("What is the personal loan rate?", "hi", "en"), ("मुझे पर्सनल लोन चाहिए", "en", "hi")])
def test_naming_a_product_does_not_change_the_language(text, call, expected):
    from app.services.language import reply_language
    assert reply_language(text, "en", call) == expected


def test_a_charge_is_said_with_its_amount_date_and_type():
    """Office D10, 23 Dec: the sentence with the amount was held back (a slot that didn't exist), so only the reason was said."""
    slots = Slots({"chg.1.amount": 590.0, "chg.1.date": date(2026, 12, 5), "chg.1.type": "amb_shortfall"}, [])
    said = Checker(slots, "").sentence("It was ₹{chg.1.amount} on {chg.1.date}, for {chg.1.type}.")
    assert said == "It was ₹590 on 5 December, for not keeping the minimum balance."
    assert slots.fill("{chg.1.type}", "hi")[0] == "न्यूनतम बैलेंस न रखने"
