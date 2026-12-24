"""Knowledge-base metadata and the checks that run in code before the answer model sees any passage (PHASE-4-PLAN §5).

Document-level tags, not per-figure records. The product and variant come from the chunk's own heading path
("CASA+TD KB › AU Swadesh Savings Account › Fees & Charges"); the document type and its authority come from rules on the
title and category, and a person can correct them on the KB page (stored in `documents.tags`).

Checks (all deterministic, so the model never has to choose between sources):
1. variant_gate:      a generic question about a product family ("minimum balance for a savings account") whose best
                      passages belong to particular variants is a CLARIFY decided here, naming the variants.
2. select_sources:    drops expired or superseded documents and passages that try to instruct the model, and for a rate
                      question an undated guide's old deposit rate when a dated rate card for that deposit is there.
3. provenance:        each passage is labelled with its document type and effective date for the answer step.
"""

import re
from datetime import date

from app.domain import Hit

AUTHORITY = {"rate_card": 5, "schedule_of_charges": 4, "terms": 3, "product_guide": 2, "policy": 2, "faq": 2, "brochure": 1,
             "offer": 1, "form": 1, "corporate": 1, "article": 0}
_FAMILY = re.compile(r"^(?P<variant>.+?) (?P<family>Savings Account|Credit Card|Current Account|Fixed Deposit|Debit Card)$", re.I)


_RATE = re.compile(r"\b(rate|rates|interest|byaaj|roi|p\.a\.)\b|%|ब्याज|दर", re.I)


_YEARLY_RATE = re.compile(r"\d\s*%\s*(p\.?\s?a\b|per annum|interest)|(?:up ?to|rates? of)\s+\d+(\.\d+)?\s*%", re.I)
_DEPOSIT_KIND = {"fixed": re.compile(r"\b(fixed|term) deposits?\b|\bfds?\b", re.I),
                 "recurring": re.compile(r"\brecurring deposits?\b|\brds?\b", re.I),
                 "savings": re.compile(r"\bsavings\b", re.I)}


def _deposit_kinds(h: Hit, text: str = "") -> set[str]:
    """Which deposits this passage is about, from its title and headings (and `text`, when given)."""
    return {k for k, pattern in _DEPOSIT_KIND.items() if pattern.search(f"{h.document_title} {h.section_path} {text}")}


def _for_whom(h: Hit) -> set[str]:
    """Rates that are not for everybody: a newer card for one of these says nothing about the others."""
    return {w for w in ("nre", "nro", "nri", "fcnr", "bulk", "senior", "tax")
            if re.search(rf"\b{w}\b", f"{h.document_title} {h.section_path}", re.I)}


def product_of(section_path: str) -> tuple[str, str]:
    """(family, variant) from the product heading in a chunk path, e.g. ("Savings Account", "Swadesh"); ("", "") when the
    passage is not about one particular product variant (overviews, comparisons, rate cards, app features)."""
    parts = [p.strip() for p in section_path.split("›")]
    if len(parts) < 3 or not parts[1].startswith("AU "):
        return "", ""
    m = _FAMILY.match(parts[1][3:].strip())
    return (m.group("family").title(), m.group("variant").strip()) if m else ("", "")


def doc_type_of(title: str, category: str | None = None, tags: dict | None = None) -> str:
    if tags and tags.get("doc_type") in AUTHORITY:
        return tags["doc_type"]
    t = f"{title} {category or ''}".lower()
    if re.search(r"rates?[- ]at[- ]a[- ]glance|rate card|\brates\b", t):
        return "rate_card"
    if re.search(r"schedule of (charges|fees)|charges|tariff", t):
        return "schedule_of_charges"
    if re.search(r"terms|conditions", t):
        return "terms"
    if re.search(r"polic", t):
        return "policy"
    if "faq" in t:
        return "faq"
    return "brochure" if "brochure" in t else "product_guide"


def doc_tags(title: str, category: str | None, stored: dict | None) -> dict:
    """The effective tags of a document: rules first, then whatever a person set on the KB page."""
    stored = stored or {}
    doc_type = doc_type_of(title, category, stored)
    return {"doc_type": doc_type, "authority": int(stored.get("authority") or AUTHORITY[doc_type]),
            "effective_to": stored.get("effective_to"), "superseded_by": stored.get("superseded_by"),
            "instruction_flag": bool(stored.get("instruction_flag"))}


def hit_type(h: Hit) -> str:
    return doc_type_of(h.document_title, h.doc_category, h.doc_tags)


def select_sources(question: str, context: list[Hit], today: date) -> tuple[list[Hit], list[str]]:
    """The passages the answer step may use, and what was dropped and why (kept in the trace)."""
    notes: list[str] = []
    kept = []
    for h in context:
        tags = h.doc_tags or {}
        if h.effective_from and str(h.effective_from) > today.isoformat():
            notes.append(f"dropped {h.document_title}: not effective yet")
        elif tags.get("superseded_by") or (tags.get("effective_to") and str(tags["effective_to"]) < today.isoformat()):
            notes.append(f"dropped {h.document_title}: expired or superseded")
        elif tags.get("instruction_flag") and _looks_like_instruction(h.text):
            notes.append(f"dropped a passage of {h.document_title}: it tries to instruct the assistant")
        else:
            kept.append(h)
    if _RATE.search(question):
        # A dated rate card outranks an undated guide that quotes an old "up to 7.90% p.a." for the same kind of deposit.
        # Only that passage goes: dropping everything but the card (until 23 Dec) lost the processing fee in "what rate
        # and processing fee" and the tax rule in "is NRE interest taxable". A product the caller named must be on the
        # card itself, else its guide stays (office B2, 22 Dec: the Swadesh rate).
        top = max((h.rerank_score or 0 for h in kept), default=0)
        cards = [h for h in kept if h.effective_from and hit_type(h) == "rate_card" and "%" in h.text
                 and (h.rerank_score or 0) >= 0.5 * top]
        # two cards for the same deposit, each with its date: the newer one is what the bank pays today
        out_of_date = [a for a in cards if (kinds := _deposit_kinds(a)) and any(
            str(b.effective_from) > str(a.effective_from) and kinds <= _deposit_kinds(b) and _for_whom(a) == _for_whom(b) for b in cards)]
        if out_of_date:
            notes.append(f"rate question: dropped {len(out_of_date)} passage(s) of an older rate card for the same deposit")
            kept, cards = [h for h in kept if h not in out_of_date], [h for h in cards if h not in out_of_date]
        named = {v.lower() for h in kept for v in [product_of(h.section_path)[1]] if v and v.lower() in question.lower()}
        covered = {k for c in cards for k in _deposit_kinds(c, c.text)} if all(any(v in c.text.lower() for c in cards) for v in named) else set()
        old = [h for h in kept if not h.effective_from and _YEARLY_RATE.search(h.text) and (k := _deposit_kinds(h)) and k <= covered]
        if old:
            notes.append(f"rate question: dropped {len(old)} undated passage(s) quoting a rate the dated rate card gives")
            kept = [h for h in kept if h not in old]
    return kept, notes


# ───────── which passages go to the answer model (relevance, identity, duplicates) ─────────


def _name_re(name: str) -> re.Pattern:
    # "Zenith" must not match "Zenith+" (two different cards); spaces and case do not matter
    return re.compile(rf"(?<![\w]){re.escape(name.strip().lower())}(?![\w+])", re.I)


def about(h: Hit, name: str) -> bool:
    """Is this passage about the named product? Its product heading names it, or its text does (a rate card, an
    overview, or another product's comparison table that covers it). Found by replaying the golden set: "Which debit card
    comes with a Digital account?" is answered by the Kids account's comparison table."""
    variant = product_of(h.section_path)[1]
    if variant and _name_re(name).search(variant.lower()):
        return True
    return bool(_name_re(name).search(f"{h.section_path} {h.text}"))


def _looks_like_instruction(text: str) -> bool:
    from app.services.guard import instruction_like

    return instruction_like(text)


def provenance(h: Hit) -> str:
    kind = hit_type(h).replace("_", " ")
    return f"{kind}, effective {h.effective_from}" if h.effective_from else kind
