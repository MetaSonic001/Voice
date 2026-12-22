"""Sentence splitting, redaction and turn-taking rules (pure functions)."""

import pytest

from app.services.privacy import redact
from app.services.sentences import SentenceSplitter
from app.voice.turntaking import classify_barge, incomplete, is_noise


def split_stream(chunks: list[str]) -> list[str]:
    s = SentenceSplitter()
    out = [x for c in chunks for x in s.feed(c)]
    return out + s.flush()


def test_citation_marker_stays_with_its_sentence_across_chunks():
    assert split_stream(["The fee is Rs 4,999.", " ", "[1]", " Waived on 8 lakh spend [2]."]) == [
        "The fee is Rs 4,999. [1]", "Waived on 8 lakh spend [2]."]


def test_decimals_and_abbreviations_do_not_split():
    assert split_stream(["Rate is 7.10% p.a. for 2 years [1]. Seniors get 7.60% [1]."]) == [
        "Rate is 7.10% p.a. for 2 years [1].", "Seniors get 7.60% [1]."]


def test_hindi_danda_splits():
    assert split_stream(["दर 7.10% है [1]। वरिष्ठ नागरिकों को 7.60% [1]।"]) == ["दर 7.10% है [1]।", "वरिष्ठ नागरिकों को 7.60% [1]।"]


@pytest.mark.parametrize("text,expected", [
    ("my account 10020030001 balance", "my account [number] balance"),
    ("card 4111 1111 1111 1111", "card [card]"),  # Luhn-valid
    ("card 4111 1111 1111 1112", "card [number]"),  # long digits that fail Luhn are still masked
    ("my aadhaar 2345 6789 0124", "my aadhaar [aadhaar]"),  # Verhoeff-valid
    ("call me on 9876543210", "call me on [phone]"),
    ("call +91 98765 43210", "call [phone]"),
    ("account number 4521 8890 12 please", "account number [number] please"),
    ("I paid ₹1,50,000 on 12 Nov, ending 4521", "I paid ₹1,50,000 on 12 Nov, ending 4521"),  # financial facts stay
    ("OTP is 482913", "OTP is [secret]"),
    ("PAN ABCDE1234F", "PAN [pan]"),
    ("mail me at a.b@example.com", "mail me at [email]"),
    ("FD of 500000 for 2 years", "FD of 500000 for 2 years"),  # amounts stay
    ("number saat ek shunya saat chaar do shunya teen chhah nau", "number [number]"),  # spoken digits
    ("नंबर सात एक शून्य सात चार दो", "नंबर [number]"),
    ("pay anjali@okaxis", "pay [upi]"),
    ("ek do teen baar", "ek do teen baar"),  # ordinary speech stays
    # not personal data, kept (call b7f369eb, 18 Dec: a turn hash was logged as "dffe[number]e1")
    ("hash dffe0263281658e1", "hash dffe0263281658e1"),
    ("at 2026-12-18 12:27:03.123+05:30", "at 2026-12-18 12:27:03.123+05:30"),
    ("score 0.9712345678901234", "score 0.9712345678901234"),
    # still masked next to punctuation or Hindi letters
    ("Mobile No.9876543210", "Mobile No.[phone]"),
    ("मेरा नंबर 9876543210है", "मेरा नंबर [phone]है"),
])
def test_redaction(text, expected):
    assert redact(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("I want to know the FD rate and", True), ("mujhe FD ke baare mein, matlab", True), ("FD rate kya hai aur", True),
    ("What is the FD rate?", False), ("FD rate batao", False), ("", False),
    ("so, you know", True), ("hmm", True), ("matlab", True), ("balance batao", False),
    # speech-to-text ends a pause with a full stop (call eacbecae, 22 Dec: both were answered mid-sentence)
    ("Yeah, I was not about.", True), ("Um. I want to.", True), ("मुझे loan के बारे में।", True),
    ("mujhe FD ke baare mein.", True), ("I want to?", False), ("FD ke baare mein.", False), ("Savings mein.", False),
    ("Ya.", False), ("I want to take a loan.", False), ("मुझे loan चाहिए।", False), ("What is it.", False),
])
def test_incomplete(text, expected):
    assert incomplete(text) is expected


@pytest.mark.parametrize("text,no_speech,verdict", [
    ("haan", 0.0, "backchannel"), ("hmm ok", 0.0, "backchannel"), ("ruko", 0.0, "interrupt"),
    ("wait, what about seniors?", 0.0, "interrupt"), ("", 0.0, "noise"), ("Thank you.", 0.0, "noise"),
    ("anything", 0.9, "noise"), ("the minimum balance is ten thousand", 0.0, "echo"),
    ("haan but what about the senior citizen rate", 0.0, "interrupt"),
])
def test_barge_classification(text, no_speech, verdict):
    agent = "The minimum balance is ten thousand rupees for urban branches."
    assert classify_barge(text, no_speech, agent) == verdict


def test_noise():
    assert is_noise("  ", 0.0) and is_noise("धन्यवाद", 0.0) and not is_noise("FD rate", 0.1)


def test_au_is_said_the_chosen_way_only_in_speech():
    from app.services import pronunciation as p

    # Fixed by the owner on 6 Nov 2026: English / Hinglish "A.U.", Hindi "एयू". No listening page any more.
    assert p.say("AU 0101 app", "hi") == "एयू शून्य एक शून्य एक app"
    assert p.say("This is AU Bank", "en") == "This is A.U. Bank" and p.say("This is AU Bank", "hinglish") == "This is A.U. Bank"
    assert p.say("AUDIT", "en") == "AUDIT"  # only the word AU


def test_reply_language_follows_the_callers_words_not_one_misheard_filler():
    from app.services.language import reply_language
    # live call 7fa9b902: an English "hey" heard as "हो" turned the whole English sentence into a Hindi reply
    assert reply_language("हो. Okay, so I want to know when was my last home loan EMI?", "hi", "en") == "en"
    assert reply_language("हो.", None, "en") == "en"  # only a filler: the call's language
    assert reply_language("Yes.", "en", "hi") == "hi"
    assert reply_language("मुझे मेरा account balance बताइए।", "hi", "en") == "hi"  # mostly Devanagari
    assert reply_language("मेरा balance", "hi", "en") == "hi"  # half and half: the LLM's label
    assert reply_language("Mera balance kya hai?", "hi", "en") == "hinglish"  # Latin letters are never Hindi
    assert reply_language("Pichhli EMI kab kati thi?", "hinglish", "en") == "hinglish"
    assert reply_language("Okay, and how much is available?", "hi", "hi") == "en"
    assert reply_language("नमस्ते", None, "en") == "en"  # a greeting alone sets nothing
    assert reply_language("Can you speak in Hindi please?", "en", "en") == "hi"  # an explicit choice, in Latin letters
    assert reply_language("English mein bolo", "hinglish", "hi") == "en"
    assert reply_language("हिंदी में बात कीजिए", "hi", "en") == "hi"


# ───────── the opener (22 Nov 2026: replaces the timed filler) ─────────

def _u(opener, kind="general", lang="en", **kw):
    from app.domain import Request, Understanding

    req = Request(kind, "What is the FD rate?", scope=kw.pop("scope", ""), goal=kw.pop("goal", "info"))
    return Understanding(lang, kind, "What is the FD rate?", "", requests=[req], opener=opener, **kw)


def test_opener_is_said_only_for_a_checked_kb_question():
    from app.services.conversation import opener_for

    assert opener_for(_u("Sure, let me check the FD rates for you"), "en", guided=False) == \
        "Sure, let me check the FD rates for you."
    assert opener_for(_u("जी, मैं FD की जानकारी देखती हूँ।", lang="hi"), "hi", guided=False).endswith("।")
    for u, why in [(_u("Let me check that.", kind="personal"), "bank data is a template, ready at once"),
                   (_u("Let me check that.", risk=["lost_card"]), "fraud has its own approved opening"),
                   (_u("Let me check that.", scope="choose"), "a guided flow asks its own question"),
                   (_u("The rate is 7.75%, let me check."), "never a figure"),
                   (_u("Which tenure do you want?"), "never a question"),
                   (_u("I've blocked it for you."), "never an outcome"),
                   (_u("Okay"), "too short"),
                   (_u(""), "nothing written")]:
        assert opener_for(u, "en", guided=False) == "", why
    assert opener_for(_u("Let me check that."), "en", guided=True) == ""  # a guided flow is waiting
    assert opener_for(_u("Let me check that."), "hi", guided=False) == ""  # reply language changed by code


@pytest.mark.parametrize("heard,verdict", [
    ("debit card", "interrupt"), ("the debit card ending two two zero eight", "interrupt"), ("Zenith Plus", "interrupt"),
    ("which card would you like to block the credit card ending two two zero eight", "echo"),  # half the question back
])
def test_naming_an_offered_option_is_an_answer_not_echo(heard, verdict):
    # call d5bce0dd: "debit card" said over the card list was dropped as echo (every word was in the agent's sentence)
    agent = "Which card would you like to block: the credit card ending two two zero eight or the debit card ending six seven one two?"
    assert classify_barge(heard, 0.0, agent) == verdict


def test_echo_of_a_short_sentence():
    assert classify_barge("ten thousand rupees", 0.0, "Ten thousand rupees.") == "echo"


def test_a_clarify_question_drops_a_rate_range_built_from_rows():
    from app.services.conversation import _no_built_range

    # call 780c1892: the range was put together from a few rows (7.60% existed elsewhere)
    rows = ["12 months: 7.25% | senior 7.75%", "5 years: 4.00% general", "2 years: 7.50% senior"]
    built = "Senior citizen rates range from 4.00% to 7.50% depending on the tenure [1][2]. For how long would you like to keep it?"
    assert _no_built_range(built, rows) == "For how long would you like to keep it?"
    stated = ["Savings interest: 3.00% to 7.00% per annum depending on the balance slab."]
    asked = "It is 3.00% to 7.00% depending on the balance [1]. What balance do you usually keep?"
    assert _no_built_range(asked, stated) == asked  # one passage states that range itself
    assert _no_built_range("It depends on the tenure [1]. How long?", rows) == "It depends on the tenure [1]. How long?"


@pytest.mark.parametrize("text,lang,said", [
    ("Your credit card ending 6712 is blocked.", "en", "ending 6 7 1 2"),
    ("आपके 6712 वाले कार्ड", "hi", "6 7 1 2 वाले"),
    ("Maine aapke 0105 par khatam hone wale number par OTP bheja", "hinglish", "0 1 0 5 par khatam"),
    ("The limit is Rs 5 Cr.", "en", "₹5 crore."),
    ("सीमा 5 Cr है", "hi", "5 करोड़"),
    ("The Laksya card", "en", "Lakshya"), ("Laksya card", "hinglish", "Lakshya"), ("Zenith+ card", "en", "Zenith Plus"),
    ("Download the AU 0101 app. The fee is ₹2500.", "en", "zero one zero one app. The fee is ₹2500."),  # amounts stay numbers
])
def test_spoken_endings_crore_and_names(text, lang, said):
    from app.services.numbers import speech_text

    assert said in speech_text(text, lang)


def test_zenith_plus_is_a_speech_key_term():
    from app.voice.vocab import terms_for

    terms = terms_for("base")
    assert "Zenith Plus" in terms and len(terms_for("extended")) <= 50


def test_log_lines_keep_measurements_and_mask_text():
    import json
    import logging

    from app.logs import JsonFormatter

    record = logging.LogRecord("t", logging.INFO, __file__, 1, "turn", None, None)
    record.data = {"total_ms": 123456789, "bytes": 2290000000, "score": 0.9712345678901234, "hash": "dffe0263281658e1",
                   "said": "call me on 9876543210", "nested": {"to": ["9876543210", 7]}}
    data = json.loads(JsonFormatter().format(record))["data"]
    assert data["total_ms"] == 123456789 and data["bytes"] == 2290000000 and data["score"] == 0.9712345678901234
    assert data["hash"] == "dffe0263281658e1"
    assert data["said"] == "call me on [phone]" and data["nested"] == {"to": ["[phone]", 7]}
