"""Which language to reply in: decided in code from the caller's own words, not from the LLM's label.
Shared by both conversation engines (v1 `services/conversation.py`, Vaani `agent/turn.py`)."""

import re

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# Words every Hindi or English speaker uses: on their own they say nothing about which language the caller wants.
# "हो" / "हे" are how speech recognition often writes an English "hey" (live call 7fa9b902).
_NEUTRAL = {"yes", "yeah", "yep", "ok", "okay", "sure", "no", "hello", "hi", "hey", "right", "fine", "please", "haan", "han",
            "ji", "accha", "achha", "acha", "hmm", "हाँ", "हां", "जी", "ओके", "अच्छा", "हेलो", "हैलो", "हो", "हे", "हाय",
            "namaste", "namaskar", "नमस्ते", "नमस्कार"}
# "Can you speak in Hindi?", "English mein bolo", "हिंदी में बात कीजिए": the caller's own choice, whatever script it is in.
_ASK_HINDI = re.compile(r"\b(speak|talk|reply|answer|continue|baat|bolo|boliye)\b.{0,25}\bhindi\b|\bhindi\b.{0,12}\b(mein|me|please|bolo|"
                        r"boliye|baat)\b|हिंदी में|हिन्दी में", re.I)
_ASK_ENGLISH = re.compile(r"\b(speak|talk|reply|answer|continue|baat|bolo|boliye)\b.{0,25}\benglish\b|\benglish\b.{0,12}\b(mein|me|"
                          r"please|bolo|boliye|baat)\b|इंग्लिश में|अंग्रेज़ी में|अंग्रेजी में", re.I)
# Common Hindi words written in Latin letters: two or more of them make a Latin-script sentence Hinglish, not English.
_HINGLISH_WORDS = {"hai", "hain", "kya", "kab", "kitna", "kitne", "kitni", "mera", "meri", "mere", "mujhe", "aap", "aapka",
                   "aapke", "nahi", "nahin", "kaise", "kyun", "kyon", "batao", "bataiye", "bata", "chahiye", "karna", "karo",
                   "kiya", "tha", "thi", "mein", "aur", "abhi", "wala", "wali", "baaki", "hua", "hui", "gaya", "gayi", "dijiye",
                   "paise", "paisa", "kat", "kata", "gaye", "bhi", "se", "ka", "ki", "ke", "ko", "toh", "yeh", "ye", "woh",
                   "kuch", "koi", "raha", "rahi", "rahe", "sakta", "sakti", "sakte", "chahta", "chahti", "chahte", "nikla",
                   "nikle", "dekho", "bataye", "batana", "karwa", "karwana", "kijiye", "hoga", "hogi",
                   "kyunki", "lekin", "matlab", "wapas", "kab", "kahan", "kaun", "kaunsa", "kitna", "hamara", "humara",
                   "apna", "apni", "apne", "mere", "tera", "aapki", "aapko", "unka", "uska", "iska", "isme", "usme"}


# Product words callers say in English in any language: a short reply of only these ("personal loan", "credit card")
# names a product, it doesn't choose a language (office lost-card call, 22 Dec: a Hindi call turned English on "personal loan").
_PRODUCT = {"personal", "home", "gold", "vehicle", "car", "business", "loan", "loans", "credit", "debit", "card", "cards", "fd",
            "rd", "savings", "saving", "current", "account", "emi", "balance", "kyc", "upi", "permanent", "temporary",
            "permanently", "temporarily"}


def reply_language(text: str, llm_language: str | None, fallback: str) -> str:
    """The language to reply in, decided in code from the caller's own words in this turn, not by the LLM's label.
    - An explicit request ("can you speak in Hindi?", "English mein bolo") decides first.
    - Filler words ("hey", "okay", "हाँ", "नमस्ते") are ignored; a turn with nothing else keeps `fallback` (the call's
      language), so a greeting or an acknowledgement never sets or changes it.
    - A short reply that only names a product ("personal loan") keeps it too.
    - Mostly Devanagari words -> Hindi; half and half -> the LLM's label.
    - Mostly Latin words -> English or Hinglish, never Hindi: the LLM's choice between the two stands; when it said
      Hindi, two or more romanised Hindi words make it Hinglish, else English.
    Live call 7fa9b902: "हो. Okay, so I want to know when was my last home loan EMI?" (an English "hey" heard as "हो")
    was answered in Hindi because any Devanagari letter, or the LLM's label, decided it."""
    if _ASK_HINDI.search(text) and not _ASK_ENGLISH.search(text):  # an explicit choice comes first
        return "hi"
    if _ASK_ENGLISH.search(text) and not _ASK_HINDI.search(text):
        return "en"
    words = [w for w in re.findall(r"[\wऀ-ॿ]+", text.lower()) if not w.isdigit() and w not in _NEUTRAL]
    if not words or (len(words) <= 3 and all(w in _PRODUCT for w in words)):
        return fallback
    devanagari = sum(1 for w in words if _DEVANAGARI.search(w))
    if devanagari * 2 > len(words):
        return "hi"
    if devanagari * 2 == len(words):  # half and half ("मेरा balance"): the LLM's reading of the whole sentence
        return llm_language if llm_language in ("hi", "en", "hinglish") else "hi"
    # Latin letters: any romanised Hindi word makes it Hinglish, otherwise English. The LLM's label is not used here
    # (calls a6545287, d42aa7ed, 3eab4732: plain English sentences were labelled Hinglish and answered in Hinglish).
    return "hinglish" if any(w in _HINGLISH_WORDS for w in words) else "en"


def clear_language(text: str, fallback: str) -> str:
    """The reply's language when the caller's words settle it alone; "" when it takes the LLM's reading of the sentence
    (half Hindi script, half English). Told to the model, so it writes in the language code will speak."""
    said = {reply_language(text, label, fallback) for label in ("en", "hi")}
    return said.pop() if len(said) == 1 else ""


def _carries_no_language(text: str) -> bool:
    """A short reply made only of such words ("Yes.", "Okay sure"): the call keeps its language."""
    w = re.findall(r"[\wऀ-ॿ]+", text.lower())
    return 0 < len(w) <= 3 and all(x in _NEUTRAL for x in w)
