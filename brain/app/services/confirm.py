"""Reading a caller's answer to a yes/no question ("Shall I block card ending 6712?"), in code, not by the LLM.

Deterministic on purpose: an action or a transfer happens only on a clear yes, the same way every time, in
English, Hindi and Hinglish. A question back ("which card?", "kaunsa?") or a mixed answer is "unclear", so the
agent explains and asks again instead of guessing.
"""

import re

_WORD = re.compile(r"[\w\u0900-\u0963\u0966-\u097f']+", re.UNICODE)  # not the Hindi full stop (danda, U+0964)
_YES = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "fine", "go", "ahead", "proceed", "please", "right", "correct",
    "confirm", "confirmed", "absolutely", "definitely", "do", "haan", "han", "haa", "ha", "hanji", "haanji", "ji", "jee",
    "theek", "thik", "thick", "kar", "karo", "kardo", "kariye", "kijiye", "chalega", "bilkul", "zaroor", "jarur", "sahi",
    "हाँ", "हां", "हा", "जी", "ठीक", "करो", "कर", "करिए", "कीजिए", "बिल्कुल", "ज़रूर", "जरूर", "सही", "चलेगा",
    "continue", "more", "aage", "age", "agey", "bataiye", "batao", "bolo", "आगे", "बताइए", "बताओ",
}
_NO = {
    "no", "nope", "nah", "don't", "dont", "not", "never", "cancel", "stop", "wait", "hold", "later", "nahi", "nahin",
    "nai", "mat", "ruko", "rukiye", "ruk", "abhi", "baad", "नहीं", "नही", "मत", "रुको", "रुकिए", "बाद",
}
_QUESTION = {
    "which", "what", "why", "how", "when", "where", "who", "kaun", "kaunsa", "konsa", "kaunsi", "kya", "kyun", "kyon",
    "kab", "kaise", "kis", "kitna", "कौन", "कौनसा", "कौन-सा", "क्या", "क्यों", "कब", "कैसे", "किस", "कितना",
}
_NEGATION = {"don't", "dont", "not", "never", "cancel", "nahi", "nahin", "nai", "mat", "नहीं", "नही", "मत"}
_PERMANENT = re.compile(r"permanent|hamesha|poori tarah|stolen|chori|स्थायी|हमेशा", re.I)
_TEMPORARY = re.compile(r"temporar|thodi der|kuch der|abhi ke liye|अस्थायी|कुछ देर", re.I)

# Consent is a closed vocabulary, not a search for one positive word inside an
# otherwise unknown sentence. Unknown words (including conditions) fail closed.
_CONSENT_WORDS = _YES | {
    "it", "that", "this", "my", "the", "card", "credit", "debit", "block", "unblock",
    "enable", "disable", "switch", "on", "off", "international", "online", "payments",
    "and", "then", "connect", "transfer", "me", "to", "your", "team", "agent",
    "hai", "haiye", "do", "dijiye", "karna", "karde", "ise", "isko", "aur", "mujhe",
    "है", "दो", "दीजिए", "इसे", "इसको", "और", "मुझे", "कार्ड", "ब्लॉक", "अनब्लॉक",
    "i", "you", "can", "now", "is", "a", "an", "ending", "thanks", "thank", "turn", "them", "both", "atm", "contactless",
    "someone", "person", "that's", "karke", "main", "karta", "karti", "hoon", "hun", "मैं", "करता", "करती", "हूँ", "हूं",
}
_ASSENT = _YES - {"please", "do", "go", "ahead", "kar", "कर", "continue", "more", "aage", "age", "agey",
                  "bataiye", "batao", "bolo", "आगे", "बताइए", "बताओ", "right", "correct", "sahi", "सही", "fine"}
# An instruction to do it, with no "yes" in it: "go ahead", "kar do", "block it". Only counts inside the closed vocabulary.
_DO_IT = re.compile(r"\b(go ahead|do it|do that|kar do|kar dijiye|kar de)\b|कर दो|कर दीजिए|"
                    r"^\W*(please )?(block|unblock|enable|disable|turn|switch)\b", re.I)


def read_reply(text: str, *, strict: bool = False) -> str:
    """'yes' | 'no' | 'question' | 'unclear'."""
    words = [w.lower() for w in _WORD.findall(text)]
    if not words:
        return "unclear"
    if any(w in _QUESTION for w in words) or text.strip().endswith("?"):
        return "question"
    if any(w in _NEGATION for w in words):  # "mat karo", "don't do it", "abhi nahi": a no, whatever else is said
        return "no"
    yes = sum(w in _YES for w in words)
    no = sum(w in _NO for w in words)
    if no and not yes:
        return "no"
    if yes and not no:
        if not strict:
            return "yes" if len(words) <= 8 else "unclear"
        return "yes" if (len(words) <= 16 and all(w in _CONSENT_WORDS for w in words)
                         and (any(w in _ASSENT for w in words) or _DO_IT.search(text))) else "unclear"
    if yes and no:  # "haan, but not now", "no no, go ahead"
        return "unclear"
    return "unclear"


# "No, leave it": a no that opens the sentence and drops the request, with or without punctuation after it.
_DROP_IT = re.compile(
    r"^\W*((no|nope|nah|nahi|nahin|नहीं|नही)\W+)+(thanks|thank you|leave (it|that|the card)|forget (it|that|about it)|"
    r"cancel (it|that)|don'?t (do|block|unblock) (it|that)|not now|rehne do|rehne dijiye|chhodo|chodo|mat karo|"
    r"रहने दो|रहने दीजिए|छोड़ो|छोड़ दो|मत करो)(?![\w\u0900-\u0963\u0966-\u097f])|"
    r"^\W*((actually|ok|okay|no|oh|achha|accha|arre|chalo|chaliye|अच्छा|अरे|चलो|चलिए)\W+)*(leave (it|that)|forget (it|that|about it|about that)|cancel (it|that)|don'?t (do|block|unblock) (it|that)|mat karo|rehne do|rehne dijiye|chhodo|chhod do|रहने दो|रहने दीजिए|छोड़ो|छोड़ दो)(?![\w\u0900-\u0963\u0966-\u097f])", re.I)
_PLAIN_NO = re.compile(r"^\W*((ji|जी)\W+)?((no|nope|nah|nahi|nahin|नहीं|नही)(\W+(ji|जी))?[,\s]*)+[.!।]", re.I)


def declines(text: str) -> bool:
    """The caller said no to the open question, whatever else they asked in the same breath. "No, leave it. What is my
    balance?" is a question to `read_reply` (it has "what"), so the card block was asked again after a clear no
    (smoke E1, office 22 Dec). "No idea, what is a temporary block?" is not a no."""
    return read_reply(text) == "no" or bool(_DROP_IT.search(text) or _PLAIN_NO.search(text))


# A "no" with nothing else in it. Small on purpose: any other word and the agent's model reads the reply (ADR 0043).
_ONLY_NO = _NEGATION | {"no", "nope", "nah", "leave", "it", "that", "do", "thanks", "thank", "you", "please", "ji", "जी",
                        "karo", "करो", "rehne", "रहने", "दो", "dijiye", "दीजिए"}


def plain_no(text: str) -> bool:
    """Only a "no": "no", "no thanks", "nahi ji", "don't do it", "leave it"."""
    words = [w.lower() for w in _WORD.findall(text)]
    if not words or "?" in text or not all(w in _ONLY_NO for w in words):
        return False
    return any(w in _NEGATION or w in ("no", "nope", "nah") for w in words) or drops_it(text)


def plain_yes(text: str) -> bool:
    """Only a "yes": "yes", "haan ji", "ok". Used where nothing is changed by it."""
    words = [w.lower() for w in _WORD.findall(text)]
    return 0 < len(words) <= 3 and "?" not in text and all(w in _YES for w in words) and any(w in _ASSENT for w in words)


def drops_it(text: str) -> bool:
    """"No, leave it" / "रहने दो": the request itself is dropped, not only a "no" on the way to another question."""
    return bool(_DROP_IT.search(text))


def consents_to(text: str, plan: dict) -> bool:
    """True only for a clear yes to exactly this card change (ADR 0042). "ok let me think", "sure, after my payment
    clears" and "yes, the credit card" (about a debit card) are not: the agent asks again."""
    last4 = str(plan.get("last4") or "")
    said = re.sub(rf"(?<!\d){last4}(?!\d)", " ", text) if last4 else text  # "yes, 7781" names the card asked about
    return read_reply(said, strict=True) == "yes" and matches_action(said, plan)


def block_preference(text: str) -> str:
    """'permanent' | 'temporary' | '' when the caller states one while confirming a block."""
    if _PERMANENT.search(text):
        return "permanent"
    if _TEMPORARY.search(text):
        return "temporary"
    return ""


def matches_action(text: str, plan: dict) -> bool:
    """A yes accompanied by a different operation is not consent to the pending plan."""
    words = set(w.lower() for w in _WORD.findall(text))
    action = plan.get("action")
    operation_words = {"block", "unblock", "enable", "disable", "switch", "on", "off", "ब्लॉक", "अनब्लॉक"}
    if words & {"connect", "transfer"} and not words & operation_words:
        return False  # agreeing to a transfer is not agreement to the pending bank write
    if action != "controls" and words & {"enable", "disable", "switch", "on", "off"}:
        return False
    if words & {"unblock", "अनब्लॉक"} and action != "unblock":
        return False
    if words & {"block", "ब्लॉक"} and action not in ("block", "temp_block"):
        return False
    if action == "controls":
        changes = plan.get("changes") or {}
        channels = {"online": "ecom", "international": "international", "atm": "atm", "shop": "pos", "contactless": "contactless"}
        if any(word in words and channel not in changes for word, channel in channels.items()):
            return False
        if words & {"on", "enable"} and any(v is False for v in changes.values()):
            return False
        if words & {"off", "disable"} and any(v is True for v in changes.values()):
            return False
    return not (("credit" in words and plan.get("kind") != "credit") or
                ("debit" in words and plan.get("kind") != "debit"))
