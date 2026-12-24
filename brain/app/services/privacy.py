"""Masking of personal data: applied to caller text before the LLM, traces and history, and to every log line.

One rule set, regular expressions plus two checksums (microseconds per line, no model to load). It targets what a
banking caller can actually say, in digits or spoken as words ("seven one zero seven..." or "saat ek shunya..."):

| Identifier                                         | How it is found                              | Becomes      |
|----------------------------------------------------|----------------------------------------------|--------------|
| secret after OTP / PIN / CVV / password / MPIN     | keyword followed by digits                   | [secret]     |
| card number                                        | 13-19 digits that pass the Luhn check        | [card]       |
| Aadhaar                                            | 12 digits that pass the Verhoeff check       | [aadhaar]    |
| phone number                                       | Indian mobile format (10 digits, 6-9 first)  | [phone]      |
| any other long digit run (9+): account, UTR...     | length only                                  | [number]     |
| 6+ spoken digits in a row (English / Hindi)        | digit words                                  | [number]     |
| PAN, e-mail, UPI ID                                | format                                       | [pan] [email] [upi] |
| account number said in words ("account number 4521 ...") | keyword + digits                       | [number]     |

Amounts, dates, rates and "ending 4521" survive, because answers need them (financial facts are kept, identifiers
are masked). A lone 6-digit code is never pattern-matched here: the verification state decides when a typed code
is a code (services/conversation.py), so a normal 6-digit amount is not wrongly masked.

Regex and checksums are defence in depth, not a guarantee: free speech can carry PII in forms they miss. Raw audio
is not covered by text redaction. NER (e.g. Presidio) would add names and addresses at the cost of a large model per
call, and a new dependency; the bank's own data model is the better place to keep names out of logs.
"""

import re

_DIGIT_WORDS = (r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine|shunya|ek|do|teen|char|chaar|paanch|panch|"
                r"chhe|chhah|saat|aath|nau|शून्य|एक|दो|तीन|चार|पांच|पाँच|छह|छः|सात|आठ|नौ|\d)")
# Not inside a longer token of ASCII letters / digits / "_" / "." (a hex hash "dffe0263281658e1", a decimal
# the decimals of "0.9712345678"): those are not numbers someone said. "Mobile no.9876543210" is still masked, and
# Hindi letters next to it do not protect it.
_LONG_DIGITS = re.compile(r"(?<![0-9A-Za-z_])(?<!\d\.)(?:\+?91[\s-]?)?\d(?:[\s-]?\d){8,18}(?![0-9A-Za-z_])")

# Verhoeff tables (Aadhaar check digit)
_D = ((0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 2, 3, 4, 0, 6, 7, 8, 9, 5), (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
      (3, 4, 0, 1, 2, 8, 9, 5, 6, 7), (4, 0, 1, 2, 3, 9, 5, 6, 7, 8), (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
      (6, 5, 9, 8, 7, 1, 0, 4, 3, 2), (7, 6, 5, 9, 8, 2, 1, 0, 4, 3), (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
      (9, 8, 7, 6, 5, 4, 3, 2, 1, 0))
_P = ((0, 1, 2, 3, 4, 5, 6, 7, 8, 9), (1, 5, 7, 6, 2, 8, 3, 0, 9, 4), (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
      (8, 9, 1, 6, 0, 4, 3, 5, 2, 7), (9, 4, 5, 3, 1, 2, 6, 8, 7, 0), (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
      (2, 7, 9, 3, 8, 0, 6, 4, 1, 5), (7, 0, 4, 6, 9, 1, 3, 2, 5, 8))


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            n -= 9 if n > 9 else 0
        total += n
    return total % 10 == 0


def verhoeff_ok(digits: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def _classify(match: re.Match) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    if 13 <= len(digits) <= 19 and luhn_ok(digits):
        return "[card]"
    if len(digits) == 12 and digits[0] in "23456789" and verhoeff_ok(digits):
        return "[aadhaar]"
    national = digits[2:] if len(digits) == 12 and digits.startswith("91") else digits
    if len(national) == 10 and national[0] in "6789":
        return "[phone]"
    return "[number]"


_RULES = [
    (re.compile(rf"(?<![\wऀ-ॿ])(?:otp|pin|cvv|mpin|password|ओटीपी|पिन|सीवीवी|पासवर्ड)\s*(?:is|hai|है|:)?\s*(?:{_DIGIT_WORDS})(?:[\s,-]+{_DIGIT_WORDS}){{2,7}}", re.I), "[secret]"),
    (re.compile(r"(?:ओटीपी|पिन|सीवीवी|पासवर्ड)\s*(?:है|:)?\s*\d[\d\s-]{1,9}\d", re.I), "[secret]"),
    (re.compile(r"\b(?:my name is|i am called|mera naam)\s+[\w'-]+(?:\s+(?!(?:and|aur|hai|is|from|calling)\b)[\w'-]+){0,3}", re.I), "[name]"),
    (re.compile(r"मेरा नाम\s+[\wऀ-ॿ]+(?:\s+(?!है|और)[\wऀ-ॿ]+){0,2}"), "[name]"),
    (re.compile(r"\b(?:my (?:home |postal )?address is|mera address|मेरे घर का पता|मेरा पता)\s*[:=-]?\s*[^.!?\n।]{1,180}", re.I), "[address]"),
    (re.compile(r"\b(?:date of birth|dob|जन्म तिथि|जन्मतिथि)\s*(?:is|hai|है|:)?\s*\d[\d\s/.-]{4,15}", re.I), "[dob]"),
    (re.compile(r"\b(?:Bearer\s+)[A-Za-z0-9._~+/-]{12,}=*", re.I), "Bearer [secret]"),
    (re.compile(r"\b(?:sk-|ABSK)[A-Za-z0-9_-]{12,}"), "[secret]"),
    # OTP / PIN / CVV followed by digits, in English or Hindi-ish phrasing
    (re.compile(r"\b(otp|o\.t\.p|pin|cvv|mpin|tpin|password|passcode)\b([^\d]{0,15}?)(\d[\d\s-]{2,9}\d)", re.I), r"\1\2[secret]"),
    (re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b"), "[pan]"),                              # PAN
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),                           # e-mail
    (re.compile(r"\b[\w.-]{2,}@[a-z]{2,}\b", re.I), "[upi]"),                       # UPI ID (name@okaxis)
    # "account number 4521 8890 12" - the context makes even a short run an account number
    (re.compile(r"\b(account|a/c|acct|खाता)\s*(?:number|no\.?|संख्या|नंबर)\s*(?:is|hai|है)?\s*[:#-]?\s*\d[\d\s-]{3,}\d", re.I), r"\1 number [number]"),
    (_LONG_DIGITS, _classify),                                                       # card / Aadhaar / phone / account
    (re.compile(rf"(?<![\wऀ-ॿ]){_DIGIT_WORDS}(?:[\s,-]+{_DIGIT_WORDS}){{5,}}(?![\wऀ-ॿ])", re.I),
     "[number]"),                                                                   # spoken digits
    (re.compile(r"\b[a-z]?sk_[A-Za-z0-9]{16,}"), "[api key]"),                      # API keys (logs)
]


_UUID = re.compile(r"(\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\bAU\d{12}\b|\bAU-[A-Z]{2,5}-\d{8}-\d{3,6}\b"
                   r"|\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)", re.I)
# (also left alone: the bank's own reference numbers, "AU" + 12 digits - a reference for a request, not personal data;
# and a date with a time, "2026-12-18 12:27:03", which the long-digit rule read as one 10-digit number)


def redact(text: str) -> str:
    """Ids (UUIDs) are left alone so log lines and traces stay correlatable; everything else goes through the rules."""
    parts = _UUID.split(text)
    for i in range(0, len(parts), 2):  # odd parts are the UUIDs
        for pattern, repl in _RULES:
            parts[i] = pattern.sub(repl, parts[i])
    return "".join(parts)


_CODE_WORD = re.compile(r"\b(?:otp|o\.t\.p|m?pin|tpin|cvv|password|passcode)\b|ओटीपी|पिन|सीवीवी|पासवर्ड|पासकोड", re.I)
_NUMBER_WORD = re.compile(
    rf"(?<![\wऀ-ॿ])(?:{_DIGIT_WORDS}|ten|eleven|twelve|\w+teen|(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand"
    r"|double|triple|das|sau|hazaa?r|chh?ah?|दस|सौ|हज़ार|हजार|डबल|ट्रिपल|ज़ीरो|जीरो|वन|टू|थ्री|फोर|फाइव|सिक्स|सेवन|एट|नाइन)(?![\wऀ-ॿ])", re.I)


def names_a_code(text: str) -> bool:
    """The caller mentions an OTP, PIN, CVV or password, with or without its value."""
    return bool(_CODE_WORD.search(text))


def has_number_word(text: str) -> bool:
    """A number said in words, however short: "four", "forty", "double", "चार"."""
    return bool(_NUMBER_WORD.search(text))


_CODE = re.compile(r"\s*(\d[\s-]?){6}\s*")


def is_code_entry(text: str) -> bool:
    """True when the whole input is exactly six digits (a keypad code typed or sent as text) and nothing else."""
    digits = re.sub(r"[\s-]", "", text)
    return bool(_CODE.fullmatch(text)) and len(digits) == 6 and digits.isdigit()


def model_answer(turn: dict) -> str:
    """Customer-derived replies stay in the protected audit, never in model context.

    This is data minimisation, not a claim that arbitrary natural speech can be
    irreversibly anonymised with regex. It also covers mixed and repeated turns.
    """
    data = turn.get("data") or {}
    if (turn.get("contains_customer_data") or data.get("contains_customer_data") or
            data.get("personal") or data.get("journey") or turn.get("bank") or
            turn.get("intent") in ("personal", "action", "issue", "fraud", "confirmation")):
        return "(customer information handled by a verified deterministic banking workflow)"
    return redact(turn.get("answer") or "")
