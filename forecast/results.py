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
    daily: Row                         # daily p5/p25/p50/p75/p95 + deterministic (for charts)
    lateness: list[Row]                # per-customer model description
    signals_applied: list[Row]
    warnings: list[str]
    target: float
    run_id: int | None = None

    def to_dict(self) -> Row:
        return asdict(self)

    def summary_text(self) -> str:
        """Plain-English key numbers for the LLM that writes the owner note (it rephrases, never invents)."""
        w = {r["week"]: r for r in self.weekly}
        lines = [f"Forecast as of {self.as_of} ({self.n_sims:,} simulated futures, 13 weeks; "
                 f"starting balance {_money(self.start_balance)}).",
                 f"Chance of running out of cash in the next {self.horizon_weeks} weeks: {self.p_shortfall:.0%}."]
        if self.riskiest_week:
            r = w[self.riskiest_week]
            lines.append(f"Riskiest week: week {self.riskiest_week} ({r['start']} to {r['end']}), "
                         f"{r['p_negative']:.0%} chance the balance goes below zero; median lowest balance that week "
                         f"{_money(r['low_p50'])}, 1-in-10 bad case {_money(r['low_p10'])}.")
        if self.p_shortfall > 0 and self.gap.get("depth_p50") is not None:
            lines.append(f"If a shortfall happens, the median deepest point is {_money(-self.gap['depth_p50'])} "
                         f"(1-in-10: {_money(-self.gap['depth_p90'])}), below zero for about "
                         f"{self.gap['days_below_p50']:.0f} days, first on {self.gap['first_negative_date_p50']}.")
            lines.append(f"A credit line of about {_money(self.facility_needed)} would keep the risk under {self.target:.0%}.")
        if self.drivers:
            d = self.drivers[0]
            lines.append(f"Biggest single driver: {d['customer']} invoice {d['invoice_number']} "
                         f"({_money(d['amount'])}, due {d['due_date']}, expected {d['expected_pay_date']}); "
                         f"if it were paid on its due date the risk would drop by {d['risk_reduction'] * 100:.1f} points "
                         f"and the average shortfall by {_money(d['expected_gap_reduction'])}.")
        sc = self.spare_cash
        if sc.get("best_amount", 0) > 0:
            lines.append(f"Spare cash: about {_money(sc['best_amount'])} could be spent on {sc['best_date']} "
                         f"while keeping the risk from then on under {self.target:.0%}.")
        else:
            lines.append("No spare cash is safe to spend in this horizon at the current risk target.")
        return " ".join(lines)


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

    def to_dict(self) -> Row:
        return asdict(self)
