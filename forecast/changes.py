"""Proposed changes ("levers"): what the agent can do about a cash gap, and what each one costs.

Every lever is a small dataclass with
  * apply(inputs) -> inputs   a modified COPY of the forecast inputs;
  * cost(inputs, sim) -> $    expected cost, computed from the simulated futures where it depends
                              on them (overdraft interest, invoice-finance fees, discounts taken);
  * free / needs_approval     free fixes can run automatically; anything that costs money or takes
                              on debt is drafted for the owner to approve.

Because the engine uses common random numbers, evaluating a lever reruns exactly the same futures
with only that change: the difference in risk is caused by the lever, not by sampling noise.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date

import numpy as np

from forecast.engine import SimOutput
from forecast.inputs import ForecastInputs, _d


def _facility(inputs: ForecastInputs, kind: str) -> dict:
    return next((f for f in inputs.credit_facilities if f.get("type") == kind), {}) or {}


@dataclass
class Lever:
    def apply(self, inputs: ForecastInputs) -> ForecastInputs:
        raise NotImplementedError

    def cost(self, inputs: ForecastInputs, sim: SimOutput) -> float:
        return 0.0

    @property
    def free(self) -> bool:
        return True

    @property
    def needs_approval(self) -> bool:
        return not self.free

    def label(self, inputs: ForecastInputs | None = None) -> str:
        return type(self).__name__

    def describe(self) -> dict:
        return {"lever": type(self).__name__, **{k: (v.isoformat() if isinstance(v, date) else v)
                                                  for k, v in asdict(self).items()}}


@dataclass
class MoveBillToDueDate(Lever):
    """Pay a movable bill on its due date instead of early. Free; never adds risk."""
    bill_id: int

    def apply(self, inputs):
        out = inputs.copy()
        b = out.bill(self.bill_id)
        if b.is_movable and b.day < b.due_day:
            b.notes.append(f"moved from day {b.day} to due day {b.due_day}")
            b.day = b.due_day
        return out

    def label(self, inputs=None):
        if inputs:
            b = inputs.bill(self.bill_id)
            return f"Pay {b.supplier_name or b.category} bill (${b.amount:,.0f}) on its due date"
        return f"Move bill {self.bill_id} to due date"


@dataclass
class DeferBill(Lever):
    """Pay a movable bill AFTER its due date. Needs the supplier's agreement; may cost a late fee."""
    bill_id: int
    new_date: date | str

    def apply(self, inputs):
        out = inputs.copy()
        b = out.bill(self.bill_id)
        if b.is_movable:
            b.day = (_d(self.new_date) - out.as_of).days
            b.notes.append("deferred: needs supplier agreement")
        return out

    def cost(self, inputs, sim):
        b = inputs.bill(self.bill_id)
        late = max(0, (_d(self.new_date) - inputs.as_of).days - b.due_day)
        return round(b.amount * inputs.config.late_fee_monthly * late / 30, 2) if b.is_movable else 0.0

    @property
    def free(self):
        return False

    def label(self, inputs=None):
        return f"Defer bill {self.bill_id} to {self.new_date} (needs supplier agreement)"


@dataclass
class SendReminder(Lever):
    """A payment reminder takes up to `effect_days` off the customer's slip (never earlier than on time)."""
    invoice_id: int
    effect_days: int | None = None

    def apply(self, inputs):
        out = inputs.copy()
        inv = out.invoice(self.invoice_id)
        inv.reminder_days = self.effect_days if self.effect_days is not None else out.config.reminder_effect_days
        return out

    def label(self, inputs=None):
        if inputs:
            i = inputs.invoice(self.invoice_id)
            return f"Send reminder to {i.customer_name} for {i.invoice_number} (${i.amount:,.0f})"
        return f"Reminder for invoice {self.invoice_id}"


@dataclass
class EarlyPaymentDiscount(Lever):
    """Offer pct off if paid within `within_days`; accepted with a probability that is lower for slow payers."""
    invoice_id: int
    pct: float = 0.02
    within_days: int = 10
    accept_prob: float | None = None

    def apply(self, inputs):
        out = inputs.copy()
        inv = out.invoice(self.invoice_id)
        q = self.accept_prob
        if q is None:
            m = out.models.get(inv.customer_id)
            slow = m is not None and m.mean(out.config) >= out.config.slow_payer_days
            q = out.config.discount_accept_slow if slow else out.config.discount_accept_base
        inv.discount = (self.pct, self.within_days, q)
        return out

    def cost(self, inputs, sim):
        inv = inputs.invoice(self.invoice_id)
        return round(float(sim.invoice_cost.get(inv.key, np.zeros(1)).mean()), 2)

    @property
    def free(self):
        return False

    def label(self, inputs=None):
        if inputs:
            i = inputs.invoice(self.invoice_id)
            return f"Offer {i.customer_name} {self.pct:.0%} off {i.invoice_number} if paid within {self.within_days} days"
        return f"Early-payment discount on invoice {self.invoice_id}"


@dataclass
class Overdraft(Lever):
    """Use an overdraft up to `limit`: the balance may go to -limit before it counts as a shortfall.

    Cost = expected daily interest on the drawn (negative) balance, from the simulated paths, plus a
    one-off fee. Interest is not fed back into the balance (it is small next to the gap).
    """
    limit: float | None = None
    annual_rate: float | None = None
    fee: float | None = None

    def _params(self, inputs):
        f = _facility(inputs, "overdraft")
        return (float(self.limit if self.limit is not None else f.get("limit_amount") or 0.0),
                float(self.annual_rate if self.annual_rate is not None else f.get("annual_rate") or 0.095),
                float(self.fee if self.fee is not None else inputs.config.overdraft_fee_default))

    def apply(self, inputs):
        out = inputs.copy()
        limit, rate, fee = self._params(out)
        out.credit_line += limit
        out.overdraft_rate, out.overdraft_fee = rate, fee
        return out

    def cost(self, inputs, sim):
        limit, rate, fee = self._params(inputs)
        drawn = np.clip(-sim.balance, 0, limit)
        return round(float((drawn.sum(axis=1) * rate / 365).mean()) + fee, 2)

    @property
    def free(self):
        return False

    def label(self, inputs=None):
        if inputs:
            limit, rate, _ = self._params(inputs)
            bank = _facility(inputs, "overdraft").get("limit_amount")
            extra = "" if bank is None or limit <= float(bank) else f" (above the current ${float(bank):,.0f} limit: ask the bank)"
            return f"Use overdraft up to ${limit:,.0f} at {rate:.1%}{extra}"
        return "Overdraft"


@dataclass
class InvoiceFinance(Lever):
    """Get `advance` of the invoice value on `advance_date`; the rest minus fees when the customer pays.

    Fee = fee_pct per started 30 days from the advance until the customer pays, so the expected cost
    depends on how late the customer is: it is taken from the simulated payment dates.
    """
    invoice_ids: list[int] = field(default_factory=list)
    advance: float = 0.85
    fee_pct: float | None = None
    advance_date: date | str | None = None

    def apply(self, inputs):
        out = inputs.copy()
        f = _facility(inputs, "invoice_finance")
        fee = self.fee_pct if self.fee_pct is not None else float(f.get("fee_pct") or 0.025)
        day = max(1, (_d(self.advance_date) - out.as_of).days) if self.advance_date else 1
        for iid in self.invoice_ids:
            inv = out.invoice(iid)
            if inv.kind == "open" and inv.amount > 0:
                inv.finance = (self.advance, fee, day)
        return out

    def cost(self, inputs, sim):
        return round(sum(float(sim.invoice_cost.get(inputs.invoice(i).key, np.zeros(1)).mean())
                         for i in self.invoice_ids), 2)

    @property
    def free(self):
        return False

    def label(self, inputs=None):
        if inputs:
            inv = [inputs.invoice(i) for i in self.invoice_ids]
            total = sum(i.amount for i in inv)
            names = ", ".join(i.invoice_number or str(i.invoice_id) for i in inv)
            return f"Invoice finance on {names} (${total:,.0f}, {self.advance:.0%} advance)"
        return "Invoice finance"


@dataclass
class CustomChange(Lever):
    """Escape hatch: add money in (+) or out (-) on a date, e.g. 'buy the die-cutter in week 11'."""
    when: date | str
    amount: float
    description: str = "custom change"
    fixed_cost: float = 0.0

    def apply(self, inputs):
        out = inputs.copy()
        out.custom_flows.append(((_d(self.when) - out.as_of).days, float(self.amount), self.description))
        return out

    def cost(self, inputs, sim):
        return self.fixed_cost

    @property
    def free(self):
        return self.fixed_cost == 0

    @property
    def needs_approval(self):
        return True

    def label(self, inputs=None):
        sign = "+" if self.amount >= 0 else "-"
        return f"{self.description} ({sign}${abs(self.amount):,.0f} on {self.when})"


def borrows(lever: Lever) -> bool:
    """True for levers that take on debt (overdraft, invoice finance)."""
    return isinstance(lever, (Overdraft, InvoiceFinance))


def apply_all(inputs: ForecastInputs, levers: list[Lever]) -> ForecastInputs:
    out = inputs
    for lever in levers:
        out = lever.apply(out)
    return out


def total_cost(inputs_after: ForecastInputs, levers: list[Lever], sim_after: SimOutput) -> float:
    return round(sum(lv.cost(inputs_after, sim_after) for lv in levers), 2)
