"""Result objects returned by the public API. Everything is plain numbers/strings: `to_dict()` is
JSON-serialisable and is what gets stored in forecast_runs.weekly_summary / event_log.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

Row = dict[str, Any]


def _money(x: float | None) -> str:
    if x is None:
        return "n/a"
    sign = "-" if x < 0 else ""
    return f"{sign}${abs(x):,.0f}"


@dataclass
class ForecastResult:
    as_of: str
    n_sims: int
    seed: int
    config_hash: str
    model_version: str
    runtime_ms: float
    horizon_weeks: int
    start_balance: float
    balance_date: str | None
    credit_line: float
    buffer: float
    include_future_sales: bool
    weekly: list[Row]                  # per week: dates, lowest-balance percentiles, P(negative) ...
    p_shortfall: float                 # P(balance below -credit_line at any time in the horizon)
    riskiest_week: int | None
    first_risky_week: int | None       # first week with P(negative) > risk_week_threshold
    gap: Row                           # conditional on a shortfall: depth / days below / first day
    facility_needed: float             # credit line that keeps P(shortfall) <= target
    cvar_5: float                      # mean of the worst 5% lowest balances
    expected_gap: float                # average $ below the line over ALL futures (0 when no shortfall)
    drivers: list[Row]                 # invoices whose lateness drives the risk
    outflow_drivers: list[Row]         # bills whose size drives the risk
    spare_cash: Row                    # safe-to-spend amounts
    deterministic: list[Row]           # median path, weekly end + low
    daily_bands: Row                   # chart data: daily p5/p25/p50/p75/p95 lists + deterministic path + markers
    lateness: list[Row]                # per-customer model description
    signals_applied: list[Row]
    warnings: list[str]
    target: float
    run_id: int | None = None
    # ---- daily risk (primary output since mc-1.1) ----
    daily: list[Row] = field(default_factory=list)   # one row per day 1..91: bands, P(negative), flows, events
    p_shortfall_91d: float = 0.0       # P(below the line on ANY day of the horizon) (= p_shortfall)
    p_negative_91d: float = 0.0        # P(below zero on any day), ignoring any overdraft
    riskiest_day: Row | None = None    # {"date", "day", "p_negative", "p50"}
    first_risky_day: Row | None = None # first day with P(below the line) > risk_threshold
    risk_threshold: float = 0.10
    needs_action: bool = False         # p_shortfall_91d > risk_threshold
    action: str = "monitor"            # "act" | "monitor"
    next_check: str = "next material change (new invoice, bill, bank transaction or email) or the daily run"
    gaps: list[Row] = field(default_factory=list)    # risky stretches with depth, duration and causes

    def to_dict(self) -> Row:
        return asdict(self)

    def summary_text(self) -> str:
        """Plain-English key numbers for the LLM that writes the owner note (it rephrases, never invents)."""
        lines = [f"Forecast as of {self.as_of} ({self.n_sims:,} simulated futures, next {7 * self.horizon_weeks} days; "
                 f"starting balance {_money(self.start_balance)}).",
                 f"Chance the balance goes below zero on at least one day: {self.p_shortfall_91d:.0%} "
                 f"(action threshold {self.risk_threshold:.0%})."]
        if not self.needs_action:
            lines.append(f"No action needed: monitor until the {self.next_check}.")
        for g in self.gaps[:3]:
            lines.append(f"Cash gap {g['start']} to {g['end']} ({g['length_days']} day{'s' if g['length_days'] != 1 else ''}): {g['p_negative']:.0%} chance "
                         f"of going below zero, worst on {g['peak_day']}; if it happens the lowest balance is about "
                         f"{_money(g['lowest_p50'])} (1-in-10: {_money(g['lowest_p90'])}) for about "
                         f"{g['days_below_p50'] or 0:.0f} days. Why: {g['description']}")
            top = [c for c in g["causes"]][:3]
            if top:
                lines.append("Top causes: " + "; ".join(_cause_text(c) for c in top) + ".")
        if self.p_shortfall > 0 and self.facility_needed:
            lines.append(f"A credit line of about {_money(self.facility_needed)} would keep the risk under {self.target:.0%}.")
        sc = self.spare_cash
        if sc.get("best_amount", 0) > 0:
            lines.append(f"Spare cash: about {_money(sc['best_amount'])} could be spent on {sc['best_date']} "
                         f"while keeping the risk from then on under {self.target:.0%}.")
        else:
            lines.append("No spare cash is safe to spend in this horizon at the current risk target.")
        return " ".join(lines)


def _cause_text(c: Row) -> str:
    if c["type"] == "outflow":
        move = " (movable)" if c.get("is_movable") else ""
        return f"{c['label']} {_money(c['amount'])} on {c['date']}{move}"
    late = c.get("typical_days_late")
    return (f"{c['customer']} {c['invoice_number']} {_money(c['amount'])} due {c['due_date']}, "
            f"{c['p_paid_before_gap']:.0%} chance it arrives before the gap" + (f" (usually ~{late:.0f} days late)" if late else ""))


@dataclass
class ChangeEvaluation:
    label: str
    kind: str                          # lever type, or "plan"
    changes: list[Row]
    free: bool
    needs_approval: bool
    notes: list[str]
    p_shortfall_before: float
    p_shortfall_after: float
    risk_removed: float                # absolute (percentage points / 100)
    risk_removed_rel: float            # relative to before
    worst_week_p_before: float
    worst_week_p_after: float
    gap_p50_before: float | None
    gap_p50_after: float | None
    gap_p90_before: float | None
    gap_p90_after: float | None
    expected_cost: float
    cost_per_pp: float | None          # $ per percentage point of risk removed
    is_plan: bool = False
    meets_target: bool = False
    expected_gap_before: float = 0.0   # average $ below the line (all futures): moves even when P is ~100%
    expected_gap_after: float = 0.0
    gap_reduction: float = 0.0
    steps: list[Row] = field(default_factory=list)
    # ---- daily / per-gap view (mc-1.1) ----
    rank: int | None = None
    is_baseline: bool = False          # the "do nothing" row
    p_shortfall_91d_before: float = 0.0
    p_shortfall_91d_after: float = 0.0
    expected_days_below_before: float = 0.0   # average days below the line over 91 days (all futures)
    expected_days_below_after: float = 0.0
    gaps: list[Row] = field(default_factory=list)   # per baseline gap: id, dates, before/after risk, depth, duration
    touches: Row = field(default_factory=dict)      # {"invoice_ids": [...], "bill_ids": [...]} for execution
    expected_effect: str = ""                       # one line: what it does to the 91-day risk and each gap

    def to_dict(self) -> Row:
        return asdict(self)
