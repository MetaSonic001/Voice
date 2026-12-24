"""A model that never stops cannot hold a caller (office D15, 24 Dec: one line repeated for 375 s), and other causes found
in the slow call 3fb137b3 (24 Dec) that code decides on its own."""

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from app.agent.limits import estimate_usage, within
from app.agent.protocol import MAX_ALSO, MAX_LINES, OutputReader
from app.agent.search import worth_searching
from app.agent.turn import _from_earlier

pytestmark = [pytest.mark.unit, pytest.mark.brain]


def test_a_header_that_never_ends_is_closed_and_the_rest_is_not_read():
    reader, out, fed = OutputReader(), [], 0
    for delta in ["@dept general\n@lang hi\n@do connect_person {\"asked\": true}\n"] + ['@also {"label": "x", "ask": "y"}\n'] * 5000:
        out += reader.feed(delta)
        fed += 1
        if reader.runaway:
            break
    header = out[0][1]
    assert fed <= MAX_LINES and header.capability == "connect_person" and len(header.also) == MAX_ALSO
    assert reader.feed("more") == [] and reader.flush() == []


def test_a_full_but_normal_header_keeps_its_words():
    reader = OutputReader()
    items = reader.feed('@dept cards\n@lang en\n@reply other\n@covers 1\n' + '@also {"label": "a", "ask": "b"}\n' * 4 + "Sure.")
    assert not reader.runaway and items[-1] == ("text", "Sure.")


def test_the_time_limit_covers_the_whole_reply_not_each_piece():
    closed = []

    async def endless():
        try:
            while True:
                await asyncio.sleep(0.02)
                yield "x"
        finally:
            closed.append(True)

    async def go(seconds):
        got = []
        with pytest.raises(TimeoutError):
            async for piece in within(endless(), seconds):
                got.append(piece)
        return got

    assert 1 <= len(asyncio.run(go(0.2))) <= 12 and closed == [True]


def test_no_limit_and_a_normal_end():
    async def three():
        for x in "abc":
            yield x

    async def go(seconds):
        return [p async for p in within(three(), seconds)]

    assert asyncio.run(go(0)) == asyncio.run(go(5)) == ["a", "b", "c"]


def test_a_stopped_reply_is_not_free():
    meta = {"stopped": "time"}
    estimate_usage(meta, [{"role": "user", "content": "x" * 4400}], "y" * 400)
    assert meta["prompt_tokens"] == 1000 and meta["completion_tokens"] == 100 and meta["usage_estimated"]
    known = {"completion_tokens": 7}
    estimate_usage(known, [], "y")
    assert known == {"completion_tokens": 7}


@pytest.mark.parametrize("text", ["Home loan के बारे में बताइए।", "Home loan ke baare mein bataiye", "FD rate batao",
                                  "mujhe card nahi, loan chahiye"])
def test_tell_me_about_a_product_is_searched_at_once(text):
    assert worth_searching(text)


@pytest.mark.parametrize("text", ["yes please go ahead", "haan ji kar dijiye", "no no thanks", "nahi ji rehne dijiye", "4 8 2 1"])
def test_a_bare_yes_or_no_is_not_searched(text):
    assert not worth_searching(text)


def test_an_other_request_from_an_earlier_turn_is_not_a_new_one():
    earlier = ["Mujhe FD rate jaanna hai aur mera card block karna hai", "FD rate FD ka rate kya hai"]
    assert _from_earlier("FD rate kya hai", "Mera debit card block kar do", earlier)
    assert not _from_earlier("What is my balance?", "Block my card and then tell me my balance", ["What is my FD rate?"])
    assert not _from_earlier("Tell me my balance", "कार्ड ब्लॉक करो और बैलेंस बताओ", ["home loan ke baare mein"])  # translated: kept
    assert not _from_earlier("FD rate", "aur FD rate bhi batao", earlier)  # asked again now


def test_the_model_is_told_which_month_a_balance_charge_is_for():
    from app.agent.slots import holdings
    from app.domain import Charge

    account = SimpleNamespace(type="Value", last4="8001", balance=6200, available=None, hold_amount=0, hold_reason="",
                              status="active", amb_required=5000, amb_this_month=5400, debit_card=None, is_salary=False,
                              charges=[Charge(date(2026, 12, 5), "amb_shortfall", 90.0)])
    customer = SimpleNamespace(name="Imran Khan", rm_name="", accounts=[account], fds=[], loans=[], credit_cards=[])
    line = next(x for x in holdings(customer, date(2026, 12, 24)).index if x.startswith("chg.1"))
    assert "month BEFORE the charge date" in line and "not reversed" in line
