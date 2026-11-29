"""The vectorised Monte Carlo core: thousands of possible futures of the bank balance, day by day.

Method
------
The future is a grid `balance[sim, day]` (day 1 = the day after as_of). For every money movement
we draw, for all simulations at once, the day it happens and its amount, then scatter everything
into the grid with one `np.bincount` and take a cumulative sum along days. There is no Python loop
over simulations: 5,000 futures x 13 weeks take a few tens of milliseconds.

Common random numbers (important design choice)
-----------------------------------------------
Every entity (an invoice, a bill, a customer's stream of new orders, the economy-wide shock) owns
its OWN random-number stream, keyed by (seed, entity key), e.g. (42, "inv:165"). Each entity always
draws the same numbers in the same order, whether or not a lever touches it. So when we rerun the
forecast with a proposed change, simulation #17 is the same future as before in every respect
except what the change affects. "Risk removed by this fix" is then a precise paired difference,
not the noisy difference of two independent Monte Carlo runs, and a fix that cannot help can never
look helpful by luck.

Correlated shocks
-----------------
Customers are not independent: in a general slowdown everybody pays later together. Each future
gets one shared shift in days (normal, sd `shock_sd_days`, plus with probability `slowdown_prob`
an exponential slowdown of mean `slowdown_mean_days`) added to every customer's lateness.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass, field

import numpy as np

from forecast import lateness as L
from forecast.inputs import ForecastInputs


def entity_rng(seed: int, key: str) -> np.random.Generator:
    """Independent, reproducible stream per entity (stable across Python runs: CRC32, not hash())."""
    return np.random.default_rng([int(seed) & 0xFFFFFFFF, zlib.crc32(key.encode())])


@dataclass
class SimOutput:
    n: int
    seed: int
    horizon_days: int
    balance: np.ndarray            # (n, H) end-of-day balance
    inflow_mean: np.ndarray        # (H,) expected money in per day
    outflow_mean: np.ndarray       # (H,) expected money out per day (incl. misc)
    credit_line: float
    invoice_days: dict[str, np.ndarray] = field(default_factory=dict)      # key -> (n,) pay day (H+1 = later)
    invoice_received: dict[str, np.ndarray] = field(default_factory=dict)  # key -> (n,) $ received in horizon
    discount_cost: np.ndarray | None = None   # (n,) discounts given
    finance_fee: np.ndarray | None = None     # (n,) invoice-finance fees
    invoice_cost: dict[str, np.ndarray] = field(default_factory=dict)  # key -> (n,) discount + finance fee
    deterministic: bool = False

    @property
    def min_balance(self) -> np.ndarray:
        return self.balance.min(axis=1)

    @property
    def shortfall(self) -> np.ndarray:
        """(n,) bool: balance went below the available credit line at some point."""
        return self.min_balance < -self.credit_line


def _purchase_bill_day(cfg, issue_day, u):
    """Materials are billed lead +- spread days before the order ships (uniform, CRN-keyed u)."""
    lo = cfg.purchase_lead_days + cfg.purchase_lead_spread
    hi = cfg.purchase_lead_days - cfg.purchase_lead_spread
    return issue_day - np.round(hi + u * (lo - hi)).astype(int)


def _price_factor(inputs, bill_day):
    """Supplier price changes: multiply purchases billed on/after each step's day by its factor."""
    f = np.ones(np.shape(bill_day))
    for day, factor in inputs.purchase_price_steps:
        f = f * np.where(bill_day >= day, factor, 1.0)
    return f


def _shock(inputs: ForecastInputs, n: int, seed: int, deterministic: bool) -> np.ndarray:
    cfg = inputs.config
    if deterministic or cfg.zero_variance:
        return np.zeros(n, dtype=int)
    r = entity_rng(seed, "shock")
    z = r.standard_normal(n) * cfg.shock_sd_days
    slow = (r.random(n) < cfg.slowdown_prob) * r.exponential(cfg.slowdown_mean_days, n) if cfg.slowdown_mean_days > 0 else 0
    return np.round(z + slow).astype(int)


def simulate(inputs: ForecastInputs, n: int = 5000, seed: int = 42, *, deterministic: bool = False) -> SimOutput:
    """Simulate `n` futures. deterministic=True gives the single median path (n is forced to 1)."""
    cfg = inputs.config
    if deterministic:
        n = 1
    H = inputs.horizon_days
    NEVER, W = H + 1, H + 2
    shock = _shock(inputs, n, seed, deterministic)
    day_cols: list[np.ndarray] = []
    amt_cols: list[np.ndarray] = []
    inv_days, inv_recv, inv_cost = {}, {}, {}
    disc = np.zeros(n)
    fees = np.zeros(n)

    def add(day, amount):
        day = np.broadcast_to(np.asarray(day), (n,) if np.ndim(day) <= 1 else np.shape(day))
        amount = np.broadcast_to(np.asarray(amount, dtype=float), day.shape)
        day = np.clip(np.where(day > H, NEVER, day), 1, NEVER).astype(np.int64)
        if day.ndim == 1:
            day, amount = day[:, None], amount[:, None]
        day_cols.append(day)
        amt_cols.append(amount)

    # ------------------------------------------------------------------ invoices + known orders
    for inv in inputs.invoices:
        r = entity_rng(seed, inv.key)
        u_time, u_tail, u_np, u_acc, u_dd = r.random((5, n))       # always 5 draws: CRN-safe
        z_purchase = r.standard_normal(n)
        u_lead = r.random(n)
        if deterministic:
            u_time, u_tail, u_np, u_acc, u_dd = (np.full(n, v) for v in (0.5, 0.5, 1.0, 1.0, 0.5))
            z_purchase, u_lead = np.zeros(n), np.full(n, 0.5)
        if inv.amount <= 0 and inv.purchase is None:
            continue
        lower = 1 - inv.due_day
        lat = L.sample_conditional(cfg, inv.pmf, lower, u_time, u_tail)
        if inv.reminder_days:
            lat = lat - np.minimum(inv.reminder_days, np.maximum(lat, 0))
        lat = lat + shock
        day = np.maximum(inv.due_day + lat, 1)
        if inv.forced_day is not None:
            day = np.full(n, inv.forced_day)
        else:
            day = np.where(u_np < inv.nonpay_prob, NEVER, day)
        amt = np.full(n, inv.amount)
        cost = np.zeros(n)
        if inv.discount and inv.forced_day is None:
            pct, within, q = inv.discount
            dday = 1 + np.floor(u_dd * within).astype(int)
            take = (u_acc < q) & (dday < day)
            day = np.where(take, dday, day)
            amt = np.where(take, inv.amount * (1 - pct), amt)
            cost += np.where(take, inv.amount * pct, 0.0)
            disc += np.where(take, inv.amount * pct, 0.0)
        day = np.where(day > H, NEVER, day)
        if inv.finance and inv.amount > 0:
            adv, fee_pct, aday = inv.finance
            advance = adv * inv.amount
            add(np.full(n, aday), advance)
            paid_in = day <= H
            periods = np.ceil(np.maximum(np.where(paid_in, day, H) - aday, 1) / 30)
            fee = fee_pct * inv.amount * periods
            fees += fee
            cost += fee
            amt = np.where(paid_in, amt - advance - fee, 0.0)
        if inv.amount > 0:
            add(day, amt)
        inv_days[inv.key] = day
        inv_cost[inv.key] = cost
        inv_recv[inv.key] = np.where(day <= H, amt, 0.0) + (adv * inv.amount if inv.finance and inv.amount > 0 else 0.0)
        if inv.purchase is not None:
            pamt, pcv = inv.purchase
            bill_day = _purchase_bill_day(cfg, inv.issued_day, u_lead)
            buy = bill_day > 0                                # bill_day <= 0: already in upcoming_bills
            add(np.where(buy, bill_day + inputs.purchase_pay_offset, NEVER),
                np.where(buy, -pamt * np.maximum(0.0, 1 + pcv * z_purchase) * _price_factor(inputs, bill_day), 0.0))

    # ------------------------------------------------------------------ bills
    for b in inputs.bills:
        z = entity_rng(seed, b.key).standard_normal(n)
        if deterministic or b.cv <= 0:
            amount = np.full(n, b.amount)
        else:
            amount = b.amount * np.maximum(0.0, 1 + b.cv * z)
        add(np.full(n, max(b.day, 1)), -amount)

    # ------------------------------------------------------------------ new orders beyond the order book
    if cfg.include_future_sales and not deterministic and not cfg.zero_variance:
        # An order shipping within order_to_ship_days[0] of as_of would already be known, so the
        # first new invoice can't be issued before that. A customer "overdue" to order (its usual
        # gap has passed) orders within the next week.
        min_issue = cfg.order_to_ship_days[0] + 1
        g = L.grid(cfg)
        for sm in inputs.sales:
            if sm.rate_per_day <= 0 or len(sm.sizes) == 0:
                continue
            r = entity_rng(seed, f"orders:{sm.customer_id}")
            start = max(sm.last_issue_day, 0)
            K = int((H - start) / max(sm.gap_mean, 1) * 2 + 6)
            shape = 1 / sm.gap_cv ** 2
            gaps = r.gamma(shape, sm.gap_mean / shape, (n, K))
            first_late = r.random(n)
            size = sm.sizes[r.integers(0, len(sm.sizes), (n, K))]
            u = r.random((n, K))
            zp = r.standard_normal((n, K))
            issue = sm.last_issue_day + np.cumsum(gaps, axis=1)
            behind = issue[:, 0] < min_issue
            issue = issue + np.where(behind, min_issue + first_late * min(sm.gap_mean, 7) - issue[:, 0], 0.0)[:, None]
            issue = np.ceil(issue).astype(int)
            pmf = sm.pmf if sm.pmf is not None else L.prior_pmf(cfg, False)
            cdf = np.cumsum(pmf)
            lat = g[np.minimum(np.searchsorted(cdf, u * cdf[-1]), len(g) - 1)]
            pay = np.maximum(issue + sm.terms_days + lat + shock[:, None], issue)
            valid = issue <= H
            add(np.where(valid, pay, NEVER), np.where(valid, size, 0.0))
            if cfg.estimate_purchases and inputs.purchase_ratio > 0:
                bill_day = _purchase_bill_day(cfg, issue, r.random((n, K)))
                buy = valid & (bill_day > 0)          # bill_day <= 0: already in upcoming_bills
                pday = bill_day + inputs.purchase_pay_offset
                pamt = (inputs.purchase_ratio * size * np.maximum(0.0, 1 + cfg.purchase_noise_cv * zp)
                        * _price_factor(inputs, bill_day))
                add(np.where(buy, pday, NEVER), np.where(buy, -pamt, 0.0))

    # ------------------------------------------------------------------ scatter + cumulative sum
    days = np.hstack(day_cols) if day_cols else np.full((n, 1), NEVER)
    amts = np.hstack(amt_cols) if amt_cols else np.zeros((n, 1))
    idx = (np.arange(n)[:, None] * W + days).ravel()
    inflow = np.bincount(idx, weights=np.clip(amts, 0, None).ravel(), minlength=n * W).reshape(n, W)[:, 1:H + 1]
    outflow = np.bincount(idx, weights=np.clip(-amts, 0, None).ravel(), minlength=n * W).reshape(n, W)[:, 1:H + 1]
    fixed_out = np.full(H, inputs.misc_daily)
    for d, a, _label in inputs.custom_flows:
        if 1 <= d <= H:
            if a >= 0:
                inflow[:, d - 1] += a
            else:
                fixed_out[d - 1] += -a
    balance = inputs.start_balance + np.cumsum(inflow - outflow - fixed_out[None, :], axis=1)
    return SimOutput(n=n, seed=seed, horizon_days=H, balance=balance, inflow_mean=inflow.mean(axis=0),
                     outflow_mean=outflow.mean(axis=0) + fixed_out, credit_line=inputs.credit_line,
                     invoice_days=inv_days, invoice_received=inv_recv, discount_cost=disc, finance_fee=fees,
                     invoice_cost=inv_cost,
                     deterministic=deterministic)
