"""Slots: how customer facts reach the caller without reaching the model (D1, D2).

After verification, code reads the customer once and builds a `Slots` table:
- `values`: slot id -> the trusted value (an amount, a date, a status), kept in code only;
- `index`: a few lines the model reads, naming each holding and its slot ids plus yes/no facts derived in code
  ("below the minimum balance: yes"). Never an amount, a date or a name.

The model writes "Your balance is {acct.1.balance}." and `fill` replaces the slot with the value, formatted for the
reply's language. A slot the table doesn't have makes the sentence unusable (it is dropped, never guessed).
"""

import re
from dataclasses import dataclass, field
from datetime import date

from app.domain import Customer
from app.services.personal import CHARGE_NAMES, day, money

SLOT = re.compile(r"\{(name|[a-z]+(?:\.[a-z0-9_]+)+)\}")

# What each kind of holding offers, for the model's static instructions (agent/prompt.py).
FIELDS = {
    "acct": "type, last4, balance, available, hold, hold_reason, status, min_balance, avg_balance (this month), avg_last_month",
    "chg": "amount, date, type (a charge taken from an account)",
    "dc": "variant, last4, status",
    "fd": "last4, amount, rate, tenure_months, maturity_date, maturity_amount, payout, status",
    "loan": "kind, last4, rate, rate_type, outstanding, emi, next_due, emis_left, emis_paid, sanctioned, status, old_rate, rate_changed_on, bounce_charge",
    "cc": "variant, last4, limit, available, outstanding, total_due, minimum_due, due_date, status, annual_fee, "
          "lounge_left, last_payment, last_payment_on",
    "req": "ref (only after request_status)",
    "txn": "date, amount, kind, channel, status, desc, account (its last four; only after the transactions capability)",
}


@dataclass
class Slots:
    values: dict[str, object] = field(default_factory=dict)
    index: list[str] = field(default_factory=list)

    def add(self, more: "Slots") -> None:
        self.values.update(more.values)
        self.index += more.index

    def fill(self, sentence: str, lang: str) -> tuple[str, list[str]]:
        """(the sentence with every slot filled, slot ids it used). Raises KeyError on a slot the table lacks."""
        used: list[str] = []

        def one(m: re.Match) -> str:
            key = m.group(1)
            if key not in self.values:
                raise KeyError(key)
            used.append(key)
            return render(self.values[key], key, lang)

        # an amount is filled with its ₹: one the model also wrote in front of the slot is not said twice
        return re.sub(r"(?:₹|\bRs\.?|\bINR)\s*(?=₹)", "", SLOT.sub(one, sentence)), used


def render(value: object, key: str, lang: str) -> str:
    if isinstance(value, bool):
        return {"hi": ("हाँ", "नहीं")}.get(lang, ("yes", "no"))[0 if value else 1]
    if isinstance(value, date):
        return day(value, lang)
    if isinstance(value, (int, float)) and key.endswith("rate"):
        return f"{value:g}%"
    if isinstance(value, float) or key.endswith(_MONEY):
        return f"₹{money(float(value))}"
    if key.startswith("chg.") and value in CHARGE_NAMES:  # the bank's code for a charge, as a caller would say it
        return CHARGE_NAMES[value][{"hi": 1, "hinglish": 2}.get(lang, 0)]
    return str(value).replace("_", " ")


_MONEY = ("balance", "available", "hold", "min_balance", "avg_balance", "avg_last_month", "amount", "maturity_amount", "outstanding",
          "emi", "sanctioned", "limit", "total_due", "minimum_due", "annual_fee", "last_payment", "bounce_charge")


def holdings(customer: Customer, today: date) -> Slots:
    """The verified caller's holdings: values for code, an index without values for the model."""
    s = Slots(values={"name": customer.name.split()[0] if customer.name else ""})
    s.index.append("Caller verified. {name} = their first name.")
    if customer.rm_name:
        s.values["rm.name"] = customer.rm_name
        s.index.append("Priority customer. {rm.name} = their relationship manager.")
    charged = 0
    for i, a in enumerate(customer.accounts, 1):
        k = f"acct.{i}"
        s.values.update({f"{k}.type": f"{a.type} savings account", f"{k}.last4": a.last4, f"{k}.balance": float(a.balance),
                         f"{k}.available": float(a.available if a.available is not None else a.balance),
                         f"{k}.hold": float(a.hold_amount), f"{k}.hold_reason": a.hold_reason or "-",
                         f"{k}.status": a.status, f"{k}.min_balance": float(a.amb_required),
                         f"{k}.avg_balance": float(a.amb_this_month or 0)})
        below = a.amb_this_month is not None and a.amb_required and a.amb_this_month < a.amb_required
        last = ""  # from the bank's records: a charge can be for last month while this month is fine (office D10, 24 Dec)
        if a.amb_last_month is not None and a.amb_required:
            s.values[f"{k}.avg_last_month"] = float(a.amb_last_month)
            last = f", last month: {'yes' if a.amb_last_month < a.amb_required else 'no'}"
        line = (f"{k}: savings account, {a.status}, money on hold: {'yes' if a.hold_amount else 'no'}, "
                f"below minimum average balance this month: {'yes' if below else 'no'}{last}")
        if a.debit_card:
            d = f"dc.{i}"
            s.values.update({f"{d}.variant": a.debit_card.variant, f"{d}.last4": a.debit_card.last4,
                             f"{d}.status": a.debit_card.status})
            line += f"; debit card {d}, {a.debit_card.status}, works for: " + (
                ", ".join(n for n, on in (("ATM", a.debit_card.atm), ("shops", a.debit_card.pos), ("online", a.debit_card.ecom),
                                          ("tap to pay", a.debit_card.contactless), ("abroad", a.debit_card.international)) if on)
                or "nothing")
        if a.is_salary:
            line += "; salary account"
        s.index.append(line)
        for c in a.charges[:3]:
            charged += 1
            s.values.update({f"chg.{charged}.amount": float(c.amount), f"chg.{charged}.date": c.date,
                             f"chg.{charged}.type": c.type})
            s.index.append(f"chg.{charged}: charge on {k}, {c.type.replace('_', ' ')}, {'reversed' if c.reversed else 'not reversed'}")
    for i, f in enumerate(customer.fds, 1):
        k = f"fd.{i}"
        s.values.update({f"{k}.last4": f.last4, f"{k}.amount": float(f.principal), f"{k}.rate": f.rate,
                         f"{k}.tenure_months": f.tenure_months, f"{k}.maturity_date": f.maturity_date,
                         f"{k}.maturity_amount": float(f.maturity_amount), f"{k}.payout": f.payout,
                         f"{k}.status": f.status})
        soon = f.status == "active" and 0 <= (f.maturity_date - today).days <= 30
        s.index.append(f"{k}: fixed deposit, {f.status}, {f.payout} payout, auto-renew {'on' if f.auto_renew else 'off'}, "
                       f"matures within 30 days: {'yes' if soon else 'no'}")
    for i, ln in enumerate(customer.loans, 1):
        k = f"loan.{i}"
        s.values.update({f"{k}.kind": f"{ln.type} loan", f"{k}.last4": ln.last4, f"{k}.rate": ln.rate,
                         f"{k}.rate_type": ln.rate_type, f"{k}.outstanding": float(ln.outstanding),
                         f"{k}.emi": float(ln.emi), f"{k}.next_due": ln.next_due, f"{k}.emis_left": ln.emis_left,
                         f"{k}.emis_paid": ln.emis_paid, f"{k}.sanctioned": float(ln.sanctioned), f"{k}.status": ln.status})
        bounced = bool(ln.emis) and ln.emis[0].status == "bounced"
        if bounced:
            s.values[f"{k}.bounce_charge"] = float(ln.emis[0].charge)
        line = f"{k}: {ln.type} loan, {ln.rate_type} rate, {ln.status}, last EMI bounced: {'yes' if bounced else 'no'}"
        if ln.rate_changes:
            s.values.update({f"{k}.old_rate": ln.rate_changes[0].old_rate, f"{k}.rate_changed_on": ln.rate_changes[0].date})
            line += ", rate changed: yes"
        s.index.append(line)
    for i, c in enumerate(customer.credit_cards, 1):
        k = f"cc.{i}"
        s.values.update({f"{k}.variant": c.variant, f"{k}.last4": c.id[-4:], f"{k}.limit": float(c.limit),
                         f"{k}.outstanding": float(c.outstanding), f"{k}.total_due": float(c.total_due),
                         f"{k}.minimum_due": float(c.minimum_due), f"{k}.due_date": c.due_date, f"{k}.status": c.status})
        s.values.update({f"{k}.available": float(c.available), f"{k}.lounge_left": max(c.lounge_per_quarter - c.lounge_used_quarter, 0)})
        line = f"{k}: credit card, {c.status}, bill due: {'yes' if c.total_due > 0 else 'no'}, abroad: {'on' if c.international else 'off'}"
        if c.annual_fee is not None:
            s.values[f"{k}.annual_fee"] = float(c.annual_fee)
        if c.last_payment_amount is not None:
            s.values.update({f"{k}.last_payment": float(c.last_payment_amount), f"{k}.last_payment_on": c.last_payment_on})
            line += f", last bill payment {c.last_payment_status or 'received'}"
        s.index.append(line)
    if len(s.index) == 1:
        s.index.append("No accounts, deposits, loans or cards on record.")
    return s
