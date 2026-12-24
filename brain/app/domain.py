"""Plain data types shared by services and adapters. No I/O here."""

from dataclasses import dataclass, field
from datetime import date as date_type
from typing import Literal

BlockKind = Literal["heading", "para", "list", "table", "passage"]


@dataclass
class Block:
    """One structural unit from a parsed document."""

    kind: BlockKind
    text: str = ""
    level: int = 2  # headings: 1 = product/title level, 2 = section
    rows: list[list[str]] = field(default_factory=list)  # tables: first row is the header


@dataclass
class ParsedDoc:
    blocks: list[Block]
    report: dict


@dataclass
class ChunkDraft:
    kind: Literal["text", "table"]
    section_path: str
    text: str

    @property
    def word_count(self) -> int:
        return len(self.text.split())

    @property
    def embed_text(self) -> str:
        return f"{self.section_path}\n{self.text}"


@dataclass
class Hit:
    """A candidate chunk during retrieval, with its scores from each stage."""

    chunk_id: str
    text: str
    section_path: str
    document_id: str
    document_title: str
    version_id: str
    version_no: int
    effective_from: str | None = None
    doc_category: str | None = None
    doc_tags: dict = field(default_factory=dict)  # tags a person set on the KB page (see services/kbmeta.py)
    dense_rank: int | None = None
    dense_score: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    rrf: float = 0.0
    rerank_score: float | None = None

    def brief(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "document": self.document_title,
            "version": self.version_no,
            "section": self.section_path,
            "dense_rank": self.dense_rank,
            "keyword_rank": self.keyword_rank,
            "rrf": round(self.rrf, 5),
            "rerank_score": None if self.rerank_score is None else round(self.rerank_score, 4),
            "snippet": self.text[:160],
        }


@dataclass
class Transcript:
    text: str
    language: str | None = None  # en | hi | other | None (unknown)
    no_speech: float = 0.0  # 0..1: how likely the audio held no real speech (noise, breath, music)
    latency_ms: int = 0
    confidence: float | None = None  # mean log-probability of the words (Whisper); lower = less sure. None = not reported
    compression: float = 0.0  # Whisper's compression ratio: very high means repetitive nonsense


# ───────── Bank data (read from the core-banking port; the agent never writes it except via card actions) ─────────


@dataclass
class Transaction:
    date: date_type
    description: str
    kind: str  # Credit | Debit
    amount: float
    channel: str = ""  # UPI | IMPS | NEFT | POS | ECOM | ATM | NACH | CASH | INTEREST | CHARGE
    counterparty: str = ""  # person or merchant
    status: str = "success"  # success | failed | pending | reversed
    reference: str = ""
    note: str = ""
    time: str = ""  # HH:MM


@dataclass
class Charge:
    date: date_type
    type: str  # amb_shortfall | debit_card_annual_fee | sms_alerts | emi_bounce
    amount: float
    reversed: bool = False


@dataclass
class DebitCard:
    id: str
    last4: str
    variant: str
    status: str  # active | temp_blocked | blocked
    atm: bool
    pos: bool
    ecom: bool
    contactless: bool
    international: bool
    account_last4: str = ""


@dataclass
class CardTxn:
    date: date_type
    merchant: str
    amount: float
    status: str = "success"
    international: bool = False


@dataclass
class CreditCard:
    id: str
    last4: str
    variant: str
    status: str
    limit: float
    outstanding: float
    total_due: float
    minimum_due: float
    statement_date: date_type | None = None
    due_date: date_type | None = None
    last_payment_on: date_type | None = None
    last_payment_amount: float | None = None
    last_payment_status: str | None = None  # posted | processing
    previous_bill_paid: bool | None = None
    annual_fee: float | None = None
    annual_fee_charged_on: date_type | None = None
    annual_fee_waiver_spend: float | None = None
    spend_last_year: float | None = None
    lounge_per_quarter: int = 0
    lounge_used_quarter: int = 0
    international: bool = False
    transactions: list[CardTxn] = field(default_factory=list)  # newest first

    @property
    def available(self) -> float:
        return max(self.limit - self.outstanding, 0)


@dataclass
class Account:
    number: str
    type: str  # the savings variant: BSBDA | Digital | Vikaas | Value | Platinum | Royale | ...
    balance: float  # ledger balance
    transactions: list[Transaction] = field(default_factory=list)  # newest first
    available: float | None = None
    hold_amount: float = 0
    hold_reason: str | None = None
    status: str = "active"
    is_salary: bool = False
    branch_type: str = ""  # urban | semi_urban | rural
    amb_required: float = 0
    amb_this_month: float | None = None
    amb_last_month: float | None = None
    charges: list[Charge] = field(default_factory=list)
    debit_card: DebitCard | None = None

    @property
    def last4(self) -> str:
        return self.number[-4:]


@dataclass
class FixedDeposit:
    number: str
    principal: float
    rate: float
    opened_on: date_type
    tenure_months: int
    maturity_date: date_type
    maturity_amount: float
    payout: str  # cumulative | quarterly
    auto_renew: bool
    status: str  # active | matured | closed

    @property
    def last4(self) -> str:
        return self.number[-4:]


@dataclass
class Emi:
    due_date: date_type
    amount: float
    status: str  # paid | bounced
    reason: str | None = None
    charge: float = 0
    paid_on: date_type | None = None  # the day it was actually debited (None: not paid)


@dataclass
class RateChange:
    date: date_type
    old_rate: float
    new_rate: float
    old_emi: float
    new_emi: float


@dataclass
class Loan:
    number: str
    type: str  # home | personal | vehicle | gold | business
    rate_type: str  # fixed | floating
    rate: float
    sanctioned: float
    outstanding: float
    emi: float
    next_due: date_type | None
    emis_paid: int
    emis_left: int
    status: str = "active"
    debit_account: str | None = None
    emis: list[Emi] = field(default_factory=list)  # newest first
    rate_changes: list[RateChange] = field(default_factory=list)  # newest first

    @property
    def last4(self) -> str:
        return self.number[-4:]


@dataclass
class Customer:
    cif: str
    name: str
    mobile: str
    accounts: list[Account]
    fds: list[FixedDeposit] = field(default_factory=list)
    loans: list[Loan] = field(default_factory=list)
    credit_cards: list[CreditCard] = field(default_factory=list)
    segment: str = "regular"  # regular | senior | priority
    rm_name: str | None = None
    language: str | None = None

    @property
    def debit_cards(self) -> list[DebitCard]:
        return [a.debit_card for a in self.accounts if a.debit_card]
