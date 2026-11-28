"""Every tunable number of the forecast engine, in one place.

`ForecastConfig` is a frozen dataclass: pass `ForecastConfig(...)` or `DEFAULT.replace(...)` to
override values in tests or experiments. `config_hash()` identifies a configuration in results
and in `forecast_runs`, so a stored forecast can always be traced to the exact settings.

Values marked [tuned] were adjusted with the walk-forward backtest on the FIRST half of the seeded
history only (see docs/forecast.md, "Calibration"). Everything else is a documented prior.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field, replace

MODEL_VERSION = "mc-1.1"
RISK_THRESHOLD = 0.10          # default daily/91-day risk threshold (see ForecastConfig.risk_threshold)


@dataclass(frozen=True)
class ForecastConfig:
    # ------------------------------------------------------------------ simulation
    n_sims: int = 5000                   # futures per run (5,000 keeps P(shortfall) error under ~0.7pp)
    horizon_weeks: int = 13
    shortfall_target: float = 0.05       # risk the owner accepts ("plan until P(shortfall) <= 5%")
    risk_week_threshold: float = 0.10    # "first risky week" = first week with P(negative) above this
    # Daily risk (gaps.py). A day is "risky" when P(balance below the line) > risk_threshold, where the
    # line is 0, or -limit once an overdraft is in place. needs_action = P(shortfall in 91 days) > it.
    risk_threshold: float = RISK_THRESHOLD
    gap_merge_days: int = 2              # risky stretches separated by <= 2 safe days form one gap
    gap_cause_lookback_days: int = 7     # bills landing up to a week before a gap count as its causes
    gap_max_causes: int = 8

    # ------------------------------------------------------------------ lateness model (lateness.py)
    lateness_min: int = -60              # support of the days-late distribution (days vs due date)
    lateness_max: int = 240
    kde_bandwidth: float = 2.0           # [tuned 3->2] Gaussian jitter (days) around each past payment
    shrinkage_k: float = 1.0             # [tuned 5->1] own-history weight = n / (n + k); k=5 pulled slow
                                         # payers (FreshMart) toward the population and paid AR too early
    recency_half_life_days: float = 180  # a payment 180 days old counts half as much as one today
    # No-history priors (days late relative to the due date we will use):
    prior_small_mean: float = 3.0        # small private firms: roughly on terms, a few days late
    prior_small_sd: float = 6.0
    prior_large_shape: float = 2.0       # large companies: gamma-shaped, later and wider
    prior_large_scale: float = 7.0       #   mean = -3 + 2*7 = 11 days late, long right tail
    prior_large_offset: float = -3.0
    # Overdue invoices: lateness is sampled conditional on "not paid yet". If the customer's
    # history has less than this much probability left beyond today, use an exponential tail.
    tail_min_mass: float = 0.02
    tail_mean_days: float = 21.0         # mean extra wait in that tail (days)
    # Non-payment inside the horizon (cash simply doesn't arrive in 13 weeks):
    nonpay_base: float = 0.015
    nonpay_overdue_60: float = 0.10      # invoices already 60+ days overdue
    nonpay_overdue_days: int = 60

    # ------------------------------------------------------------------ correlated shock (engine.py)
    # One shared "everyone pays later/earlier" shift per future, in days, applied to all customers.
    # Independent customers would understate the risk of a general slowdown.
    shock_sd_days: float = 1.0           # [tuned 3->1] normal part (mild, symmetric)
    slowdown_prob: float = 0.05          # [tuned 0.10->0.05] chance a future contains a general slowdown ...
    slowdown_mean_days: float = 7.0      # ... of on average this many extra days (exponential)

    # ------------------------------------------------------------------ signals (inputs.py)
    promise_keep_default: float = 0.75   # P(payment lands near a promised date)
    promise_keep_slow_payer: float = 0.60  # for customers who usually pay 20+ days late
    slow_payer_days: float = 20.0
    promise_jitter_sd: float = 1.5       # days around a kept promise
    promise_slip_mean_days: float = 7.0  # a broken promise lands this many days later on average (exponential)
    promise_slip_mean_slow: float = 10.0 # ... for slow payers
    vague_promise_shrink: float = 0.20   # undated promise: lateness *0.8 (toward on time)
    dispute_extra_delay: int = 15        # undisputed remainder of a disputed invoice pays this much later
    dispute_mode: str = "remove"         # "remove" | "delay": disputed part never arrives in horizon
    disputed_status_extra_delay: int = 15  # status 'disputed' with no amount signal: whole invoice later
    signal_conflict_rule: str = "most_recent_wins"
    # Customer/supplier-level signals (incident-style news):
    insolvency_nonpay: float = 0.85      # "entering administration": chance an open invoice never arrives in 91 days
    lost_customer_keeps_order_book: bool = True  # "switching suppliers": confirmed orders still ship

    # ------------------------------------------------------------------ cash flows (cashflows.py)
    # Bill amount behaviour by category (finding #2):
    fixed_categories: tuple[str, ...] = ("rent", "loan", "insurance", "software")
    variable_categories: tuple[str, ...] = ("wages", "payroll_remittance", "hst", "utilities")
    volume_categories: tuple[str, ...] = ("raw_materials", "ink", "adhesive", "freight", "pallets",
                                          "tooling", "maintenance")
    variable_cv_cap: float = 0.25        # max relative spread learned for a variable stream
    variable_cv_default: float = 0.05    # when there is too little history
    # Future purchases for sales not billed yet:
    estimate_purchases: bool = True
    purchase_lead_days: int = 14         # materials are billed ~2 weeks before the order ships ...
    purchase_lead_spread: int = 14       # ... give or take this many days (uniform), so buying is smooth
    purchase_ratio_window_days: int = 90  # [tuned 180->90] recent buying follows current prices/volumes
    purchase_noise_cv: float = 0.05      # [tuned 0.10->0.05]
    # Simulated new orders beyond the known order book:
    include_future_sales: bool = True
    order_rate_window_days: int = 180    # order frequency/size learned from this window
    order_to_ship_days: tuple[int, int] = (8, 21)  # measured on seed history (PO date -> invoice)
    # Small card purchases and bank fees not covered by bills (from bank_transactions):
    include_misc_outflows: bool = True
    misc_window_days: int = 90
    # Recurring streams: project forward if the known bills stop before the horizon ends.
    project_recurring: bool = True

    # ------------------------------------------------------------------ levers (changes.py)
    reminder_effect_days: int = 5        # a reminder takes up to 5 days off the slip (never below on-time)
    discount_accept_base: float = 0.50   # P(customer takes an early-payment discount)
    discount_accept_slow: float = 0.25   # ... for slow payers
    late_fee_monthly: float = 0.015      # supplier late fee when we defer past due (1.5%/month)
    overdraft_fee_default: float = 0.0   # one-off arrangement fee if the bank charges one

    # ------------------------------------------------------------------ zero-variance mode (tests)
    zero_variance: bool = False          # every invoice pays at due + round(avg lateness); no noise

    extra: dict = field(default_factory=dict, compare=False)

    def replace(self, **changes) -> "ForecastConfig":
        return replace(self, **changes)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("extra", None)
        return d


def config_hash(cfg: ForecastConfig) -> str:
    return hashlib.sha256(json.dumps(cfg.to_dict(), sort_keys=True, default=str).encode()).hexdigest()[:12]


DEFAULT = ForecastConfig()


def zero_variance_config(**overrides) -> ForecastConfig:
    """Deterministic settings: reproduces seed/projection.py exactly (used by tests)."""
    base = dict(zero_variance=True, shock_sd_days=0.0, slowdown_prob=0.0, nonpay_base=0.0,
                nonpay_overdue_60=0.0, estimate_purchases=False, include_future_sales=False,
                include_misc_outflows=False, project_recurring=False, disputed_status_extra_delay=0,
                variable_cv_default=0.0, variable_cv_cap=0.0, purchase_noise_cv=0.0)
    base.update(overrides)
    return ForecastConfig(**base)
