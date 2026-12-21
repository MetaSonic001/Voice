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
from app.services.personal import day, money

SLOT = re.compile(r"\{([a-z]+(?:\.[a-z0-9_]+)+)\}")

# What each kind of holding offers, for the model's static instructions (agent/prompt.py).
FIELDS = {
    "acct": "type, last4, balance, available, hold, hold_reason, status, min_balance, avg_balance",
    "dc": "variant, last4, status",
    "fd": "last4, amount, rate, tenure_months, maturity_date, maturity_amount, payout, status",
    "loan": "kind, last4, rate, rate_type, outstanding, emi, next_due, emis_left, emis_paid, sanctioned, status",
    "cc": "variant, last4, limit, outstanding, total_due, minimum_due, due_date, status",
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

        return SLOT.sub(one, sentence), used


def render(value: object, key: str, lang: str) -> str:
    if isinstance(value, bool):
        return {"hi": ("हाँ", "नहीं")}.get(lang, ("yes", "no"))[0 if value else 1]
    if isinstance(value, date):
        return day(value, lang)
    if isinstance(value, (int, float)) and key.endswith("rate"):
        return f"{value:g}%"
    if isinstance(value, float) or key.endswith(_MONEY):
        return f"₹{money(float(value))}"
    return str(value).replace("_", " ")


_MONEY = ("balance", "available", "hold", "min_balance", "avg_balance", "amount", "maturity_amount", "outstanding",
          "emi", "sanctioned", "limit", "total_due", "minimum_due")


def holdings(customer: Customer, today: date) -> Slots:
    """The verified caller's holdings: values for code, an index without values for the model."""
    s = Slots(values={"name": customer.name.split()[0] if customer.name else ""})
    s.index.append("Caller verified. {name} = their first name.")
    for i, a in enumerate(customer.accounts, 1):
        k = f"acct.{i}"
        s.values.update({f"{k}.type": f"{a.type} savings account", f"{k}.last4": a.last4, f"{k}.balance": float(a.balance),
                         f"{k}.available": float(a.available if a.available is not None else a.balance),
                         f"{k}.hold": float(a.hold_amount), f"{k}.hold_reason": a.hold_reason or "-",
                         f"{k}.status": a.status, f"{k}.min_balance": float(a.amb_required),
                         f"{k}.avg_balance": float(a.amb_this_month or 0)})
        below = a.amb_this_month is not None and a.amb_required and a.amb_this_month < a.amb_required
        line = (f"{k}: savings account, {a.status}, money on hold: {'yes' if a.hold_amount else 'no'}, "
                f"below minimum average balance this month: {'yes' if below else 'no'}")
        if a.debit_card:
            d = f"dc.{i}"
            s.values.update({f"{d}.variant": a.debit_card.variant, f"{d}.last4": a.debit_card.last4,
                             f"{d}.status": a.debit_card.status})
            line += f"; debit card {d}, {a.debit_card.status}"
        s.index.append(line)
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
        s.index.append(f"{k}: {ln.type} loan, {ln.rate_type} rate, {ln.status}, last EMI bounced: {'yes' if bounced else 'no'}")
    for i, c in enumerate(customer.credit_cards, 1):
        k = f"cc.{i}"
        s.values.update({f"{k}.variant": c.variant, f"{k}.last4": c.id[-4:], f"{k}.limit": float(c.limit),
                         f"{k}.outstanding": float(c.outstanding), f"{k}.total_due": float(c.total_due),
                         f"{k}.minimum_due": float(c.minimum_due), f"{k}.due_date": c.due_date, f"{k}.status": c.status})
        s.index.append(f"{k}: credit card, {c.status}, bill due: {'yes' if c.total_due > 0 else 'no'}")
    if len(s.index) == 1:
        s.index.append("No accounts, deposits, loans or cards on record.")
    return s
