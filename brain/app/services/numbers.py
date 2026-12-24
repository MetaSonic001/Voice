"""Number handling: the figure check (no number may appear in an answer unless the sources contain it)
and speech-ready text (Indian number words).

Normalisation makes "1,00,000", "100000", "1 lakh" and "Rs 1L" compare equal, and "7.10%" equal "7.1".
"""

import re

from app.services.pronunciation import say

_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s*(lakh|lakhs|lac|lacs|l|crore|crores|cr|k|thousand|hazaar|hazar|लाख|करोड़|करोड|हज़ार|हजार))?(?![\w])", re.I)
_MULT = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "l": 1e5, "crore": 1e7, "crores": 1e7, "cr": 1e7,
         "k": 1e3, "thousand": 1e3, "hazaar": 1e3, "hazar": 1e3, "लाख": 1e5, "करोड़": 1e7, "करोड": 1e7, "हज़ार": 1e3, "हजार": 1e3}
_UNIT_AFTER = re.compile(r"\s*(months?|years?|yrs?|days?)", re.I)


def _canon(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _mentions(text: str) -> list[tuple[set[str], str]]:
    """Each number in the text as (equivalent canonical forms, following unit word)."""
    text = text.translate(_DEV_DIGITS)
    out = []
    for m in _NUM.finditer(text):
        try:
            base = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        forms = {_canon(base)}
        if m.group(2):
            forms.add(_canon(base * _MULT[m.group(2).lower()]))
        unit = _UNIT_AFTER.match(text, m.end())
        out.append((forms, unit.group(1).lower() if unit else ""))
    return out


def allowed_numbers(*texts: str) -> set[str]:
    """Every number form present in the source texts, including month<->year equivalents."""
    allowed: set[str] = set()
    for text in texts:
        for forms, unit in _mentions(text):
            allowed |= forms
            for f in forms:
                v = float(f)
                if unit.startswith("month") and v % 12 == 0:
                    allowed.add(_canon(v / 12))
                elif unit.startswith(("year", "yr")):
                    allowed.add(_canon(v * 12))
    return allowed


def unsupported_numbers(answer: str, allowed: set[str]) -> list[str]:
    """Numbers in the answer with no equivalent in `allowed`. Citation markers like [2] are ignored."""
    answer = re.sub(r"\[\d+\]", " ", answer)
    bad = []
    for forms, _ in _mentions(answer):
        if not forms & allowed:
            bad.append(sorted(forms)[0])
    return bad


# ───────── voice-safe text ─────────
# Answers are spoken: markdown and chat formatting must never reach the screen or the voice ("star star", "dash").
# Amounts, decimals, percentages, dates, "ending 4521" and citation markers are left alone.
_MD_LINE_START = re.compile(r"^\s*(?:[-*•▪◦·]+|#{1,6}|>|\d+[.)](?=\s))\s*", re.M)
_MD_EMPHASIS = re.compile(r"(\*{1,3}|_{2,3}|`+)(?=\S)(.+?)(?<=\S)\1")
_MD_LEFTOVER = re.compile(r"\*+|`+|#{2,}|(?<!\w)_{2,}|\s[-–—•]\s(?=[A-Z\u0900-\u097F*])")
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def clean_markup(text: str) -> str:
    """Plain spoken text: no bullets, headings, bold / italic marks, code ticks or emojis."""
    text = _MD_EMPHASIS.sub(r"\2", text)
    text = _MD_LINE_START.sub("", text)
    text = re.sub(r"([:.;])\s+[-–•*]\s+", r"\1 ", text)  # an inline list after a colon or a full stop
    text = _MD_LEFTOVER.sub(" ", text)
    text = _EMOJI.sub("", text)
    text = re.sub(r"\s+([,.;:?!])", r"\1", text)
    return re.sub(r"\s+", " ", text).strip(" -–—:")


_AND = {"en": "and", "hinglish": "and", "hi": "और"}


def spoken_punctuation(text: str, language: str) -> str:
    """Marks a reader skips but a voice reads or stumbles on (heard in live calls, 16 Nov 2026):
    - brackets: "mobile (ending 0105) par" -> "mobile, ending 0105, par"; the voice reads an aside as part of the
      sentence, with no pause ("on hold card authorisation pending fuel station");
    - a hyphen after a digit: "6-digit" was read "six dash digit" -> "6 digit";
    - "&": "Fraud & Risk" -> "Fraud and Risk".
    The screen and the transcript keep the written form."""
    text = re.sub(r"(\d)-(?=[^\W\d_])", r"\1 ", text)
    text = re.sub(r"\s*&\s*", f" {_AND.get(language, 'and')} ", text)
    text = re.sub(r"(?<=\w)\(s\)", "s", text)  # "account(s)"
    text = re.sub(r"\s*[()]\s*", ", ", text)  # an aside becomes a short pause on both sides (nested ones too)
    text = re.sub(r"(?:,\s*){2,}", ", ", text)  # "(card pending (fuel station))" left ", , "
    text = re.sub(r",\s*(?=[.?!।])", "", text)  # no pause right before the end of the sentence
    text = re.sub(r"^\s*,\s*", "", text)
    return text


# Marks of written text that a caller cannot hear: an aside in brackets, a semicolon, "&", "6-digit", markdown. Replies
# are written as they are said (PM review, 17 Nov): the templates are checked by a test, every call by the review.
_SCREEN_MARKS = {"brackets": re.compile(r"[()]"), "semicolon": re.compile(r";"), "ampersand": re.compile(r"&"),
                 "digit-hyphen": re.compile(r"\d-(?=[^\W\d_])|\d-\d"), "markdown": re.compile(r"\*\*|^\s*[-*•#]\s", re.M)}


def screen_marks(text: str) -> list[str]:
    """Which written-only marks a reply contains ([] = it reads as it is said). Citation markers [1] are ignored."""
    text = re.sub(r"\s*\[\d+\]", "", text or "")
    return [name for name, pattern in _SCREEN_MARKS.items() if pattern.search(text)]


# Reference and ticket numbers ("AU261116001210", "AU-CMP-20261117-0003"): a voice reads a long run of digits as one huge
# number. Said digit by digit in groups of four, the way a caller writes it down. Card / account endings (4 digits) and
# amounts are not references and are left alone.
_REFERENCE = re.compile(r"\b([A-Z]{2,}(?:-[A-Z]+)*)-?(\d[\d-]{5,}\d)\b")


def _spell_reference(m: re.Match) -> str:
    digits = m.group(2).replace("-", "")
    groups = [" ".join(digits[i:i + 4]) for i in range(0, len(digits), 4)]
    letters = " ".join(p if p == "AU" else " ".join(p) for p in m.group(1).split("-"))  # "CMP" -> "C M P"; AU via say()
    return f"{letters}, {', '.join(groups)}"


# A card, account or mobile ending ("ending 6712", "6712 वाला", "6712 par khatam"): said digit by digit, the way a caller
# checks it against the card, not "six thousand seven hundred twelve" (heard in live calls, Dec 2026).
_ENDING_BEFORE = re.compile(r"(\b(?:ending(?:\s+(?:with|in))?|account|card|अकाउंट|कार्ड)\s+)(\d{4})\b", re.I)
_ENDING_AFTER = re.compile(r"(?<![\d₹,.])\b(\d{4})(?=\s+(?:वाले|वाला|वाली|wala|wale|wali|पर\s+ख़?त्म|पर\s+खत्म|par\s+khatam))", re.I)
# "₹2 Cr", "5cr": the voice reads "Cr" as letters (or "car"). Crore / करोड़ in full.
_CRORE = re.compile(r"(\d)\s*Crs?\b", re.I)


def _digit_by_digit(digits: str) -> str:
    return " ".join(digits)


def speech_text(answer: str, language: str) -> str:
    """Text ready for TTS: no citation markers or markup, reference numbers spelled out, "Rs" / "INR" as "₹".

    Amounts and percentages are left as digits in every language: Sarvam (bulbul v3 and later) reads numbers itself
    (the English number-to-words step was for the Edge voices; removed 22 Nov 2026).
    """
    text = say(_REFERENCE.sub(_spell_reference, clean_markup(re.sub(r"\s*\[\d+\]", "", answer))), language)
    text = re.sub(r"\s*;\s+", ". ", text)  # a semicolon joins two ideas: spoken, a full stop gives the caller a pause
    text = spoken_punctuation(text, language)
    text = re.sub(r"\b(Rs\.?|INR)\s*", "₹", text)
    text = _CRORE.sub(lambda m: f"{m.group(1)} {'करोड़' if language == 'hi' else 'crore'}", text)
    text = _ENDING_BEFORE.sub(lambda m: m.group(1) + _digit_by_digit(m.group(2)), text)
    text = _ENDING_AFTER.sub(lambda m: _digit_by_digit(m.group(1)), text)
    if language == "en":
        text = re.sub(r"\bp\.a\.", "per annum", text)  # an abbreviation, not a number
    return re.sub(r"\s+", " ", text).strip()


# ───────── figures written in words ─────────
# Answers must state rates and amounts in digits, so the check above can verify them against the sources.
# A unit word (percent, lakh, crore, rupees, प्रतिशत, ...) must therefore follow a digit, and "<number word> point
# <number word>" is never allowed. This catches any spelling of the number ("saat point paanch", "pachhattar
# hazaar", "सात दशमलव छह") without having to list every Hindi number.
_MONEY_UNIT = (r"percent|per\s+cent|pratishat|lakhs?|lacs?|crores?|hazaa?r|thousand|rupees?|rupaye|rupaiye|"
         r"प्रतिशत|लाख|करोड़|करोड|हज़ार|हजार|रुपये|रुपए")
_MONEY_UNIT_AFTER = re.compile(rf"(?:^|(\S+)\s+)({_MONEY_UNIT})(?![\wऀ-ॿ])", re.I)
_SMALL = (r"zero|one|two|three|four|five|six|seven|eight|nine|ek|do|teen|char|chaar|paanch|panch|chhe|chhah|saat|"
          r"aath|nau|शून्य|एक|दो|तीन|चार|पांच|पाँच|छह|सात|आठ|नौ")
_WORD_POINT = re.compile(rf"(?<![\wऀ-ॿ])({_SMALL})\s+(point|dashamlav|दशमलव)\s+({_SMALL})(?![\wऀ-ॿ])", re.I)


# Words before a unit that make it no figure at all: "how many rupees", "in lakhs", "the percent", "कितने रुपये"
_NO_FIGURE = set("how many much in the of per each some few more any and or to for as that this your what which kitne kitna kitni "
                 "kuch zyada ke ka ki ko mein aur ya har कितने कितना कितनी कुछ ज़्यादा के का की को में और या हर इस उस".split())


def spelled_figures(sentence: str) -> list[str]:
    """Rates/amounts written in words in an answer sentence (each one fails the figure check)."""
    found = [m.group(0) for m in _WORD_POINT.finditer(sentence)]
    for m in _MONEY_UNIT_AFTER.finditer(sentence):
        before = (m.group(1) or "").strip("\"'(,.।?!").lower()
        if before and not re.search(r"\d", before) and before not in ("₹", "rs") and before not in _NO_FIGURE:
            found.append(m.group(0).strip())
    return found
