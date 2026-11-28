"""Presentation-ready PNG charts (matplotlib, no display needed). Saved to out/charts/ by default."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

from forecast.results import ForecastResult  # noqa: E402

OUT = Path("out/charts")
BLUE, LIGHT, RED, GREY, GREEN = "#2563eb", "#93c5fd", "#dc2626", "#6b7280", "#16a34a"
MARK = {"wages": ("payroll", "#7c3aed"), "payroll_remittance": ("CRA", "#db2777"), "hst": ("HST", "#ea580c"),
        "rent": ("rent", "#0891b2")}


def _style(ax, title):
    ax.set_title(title, loc="left", fontsize=13, fontweight="bold")
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=0.25)


def _k(x, _pos=None):
    return f"${x / 1000:,.0f}k"


def _dates(r: ForecastResult):
    return [date.fromisoformat(d) for d in r.daily["dates"]]


def _fan(ax, r: ForecastResult, color=BLUE, light=LIGHT, label="median", alpha=1.0):
    x = _dates(r)
    ax.fill_between(x, r.daily["p5"], r.daily["p95"], color=light, alpha=0.35 * alpha, lw=0, label="5–95% of futures")
    ax.fill_between(x, r.daily["p25"], r.daily["p75"], color=light, alpha=0.75 * alpha, lw=0, label="25–75%")
    ax.plot(x, r.daily["p50"], color=color, lw=2, label=label)


def fan_chart(r: ForecastResult, path: str | Path | None = None, title: str | None = None) -> Path:
    fig, ax = plt.subplots(figsize=(11, 5.2))
    _fan(ax, r)
    x = _dates(r)
    if r.daily.get("deterministic"):
        ax.plot(x, r.daily["deterministic"], color=GREY, lw=1.3, ls="--", label="single 'typical' path")
    ax.axhline(0, color=RED, lw=1)
    if r.credit_line:
        ax.axhline(-r.credit_line, color=RED, lw=1, ls=":", label=f"credit line -${r.credit_line:,.0f}")
    if r.riskiest_week:
        w = r.weekly[r.riskiest_week - 1]
        ax.axvspan(date.fromisoformat(w["start"]), date.fromisoformat(w["end"]), color=RED, alpha=0.08,
                   label=f"riskiest week ({r.riskiest_week})")
    lo = ax.get_ylim()[0]
    for m in r.daily.get("markers", []):
        name, col = MARK.get(m["category"], (m["category"], GREY))
        ax.plot([date.fromisoformat(m["date"])], [lo], marker="|", ms=12, color=col)
    for cat, (name, col) in MARK.items():
        ax.plot([], [], marker="|", ls="", ms=10, color=col, label=name)
    ax.yaxis.set_major_formatter(_k)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    _style(ax, title or f"Bank balance, next {r.horizon_weeks} weeks (as of {r.as_of}) — P(run out of cash) {r.p_shortfall:.0%}")
    ax.legend(loc="upper left", fontsize=8, ncol=3, frameon=False)
    return _save(fig, path or OUT / "fan.png")


def shortfall_bars(r: ForecastResult, path: str | Path | None = None, threshold: float = 0.10) -> Path:
    fig, ax = plt.subplots(figsize=(9, 4))
    weeks = [w["week"] for w in r.weekly]
    p = [w["p_shortfall"] for w in r.weekly]
    ax.bar(weeks, p, color=[RED if v > threshold else LIGHT for v in p])
    ax.axhline(threshold, color=GREY, ls="--", lw=1, label=f"alert threshold {threshold:.0%}")
    for wk, v in zip(weeks, p):
        ax.text(wk, v + 0.01, f"{v:.0%}", ha="center", fontsize=8)
    ax.set_xticks(weeks)
    ax.set_xlabel("forecast week")
    ax.set_ylim(0, 1.08)
    ax.yaxis.set_major_formatter(lambda v, _p: f"{v:.0%}")
    _style(ax, "Chance the balance goes below zero, by week")
    ax.legend(frameon=False, fontsize=8)
    return _save(fig, path or OUT / "shortfall_by_week.png")


def before_after(before: ForecastResult, after: ForecastResult, path: str | Path | None = None,
                 label_after: str = "with recommended plan") -> Path:
    fig, axes = plt.subplots(1, 2, figsize=(14, 5), sharey=True)
    for ax, r, name in ((axes[0], before, "today"), (axes[1], after, label_after)):
        _fan(ax, r, color=BLUE if r is before else GREEN, light=LIGHT if r is before else "#86efac")
        ax.axhline(0, color=RED, lw=1)
        if r.credit_line:
            ax.axhline(-r.credit_line, color=RED, lw=1, ls=":", label=f"credit line -${r.credit_line:,.0f}")
        ax.yaxis.set_major_formatter(_k)
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
        _style(ax, f"{name}: P(shortfall) {r.p_shortfall:.0%}")
        ax.legend(loc="upper left", fontsize=8, frameon=False)
    return _save(fig, path or OUT / "before_after.png")


def drivers_chart(r: ForecastResult, path: str | Path | None = None) -> Path:
    d = list(reversed(r.drivers[:5]))
    fig, ax = plt.subplots(figsize=(9, 3.8))
    labels = [f"{x['customer']} {x['invoice_number']}\n${x['amount']:,.0f}, due {x['due_date']}" for x in d]
    use_gap = all(x["risk_reduction"] < 0.005 for x in d)
    vals = [x["expected_gap_reduction"] if use_gap else x["risk_reduction"] * 100 for x in d]
    ax.barh(labels, vals, color=BLUE)
    for i, v in enumerate(vals):
        ax.text(v, i, f" ${v:,.0f}" if use_gap else f" {v:.1f} pts", va="center", fontsize=8)
    ax.set_xlabel("average shortfall removed if paid on its due date ($)" if use_gap
                  else "risk removed if paid on its due date (percentage points)")
    _style(ax, "What drives the risk: invoices")
    ax.tick_params(axis="y", labelsize=8)
    return _save(fig, path or OUT / "drivers.png")


def backtest_chart(report, path: str | Path | None = None) -> Path:
    fig, axes = plt.subplots(1, 3, figsize=(16, 4.5))
    test = report.periods["test_half"] if report.periods["test_half"].get("n_dates") else report.periods["all"]
    tune = report.periods["tuning_half"]
    weeks = list(range(1, len(test["coverage_80_by_week"]) + 1))
    ax = axes[0]
    ax.plot(weeks, test["coverage_80_by_week"], marker="o", color=BLUE, label="p10–p90 (test half)")
    ax.plot(weeks, test["coverage_90_by_week"], marker="s", color=GREEN, label="p5–p95 (test half)")
    if tune.get("n_dates"):
        ax.plot(weeks, tune["coverage_80_by_week"], ls=":", color=BLUE, alpha=0.6, label="p10–p90 (tuning half)")
    ax.axhline(0.8, color=BLUE, ls="--", lw=0.8)
    ax.axhline(0.9, color=GREEN, ls="--", lw=0.8)
    ax.set_ylim(0, 1.05)
    ax.set_xlabel("forecast week")
    _style(ax, "Band coverage (targets 80% / 90%)")
    ax.legend(fontsize=8, frameon=False)
    ax = axes[1]
    ax.bar(weeks, test["mae_by_week"], color=LIGHT, label="median abs. error")
    ax.plot(weeks, test["bias_by_week"], color=RED, marker=".", label="bias (forecast − actual)")
    ax.axhline(0, color=GREY, lw=0.8)
    ax.yaxis.set_major_formatter(_k)
    ax.set_xlabel("forecast week")
    _style(ax, "Error of the median by week (test half)")
    ax.legend(fontsize=8, frameon=False)
    ax = axes[2]
    rel = test.get("reliability", [])
    ax.plot([0, 1], [0, 1], color=GREY, ls="--", lw=0.8)
    ax.scatter([b["mean_predicted"] for b in rel], [b["observed"] for b in rel],
               s=[20 + b["n"] for b in rel], color=BLUE, alpha=0.8)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_xlabel("predicted probability")
    ax.set_ylabel("observed frequency")
    _style(ax, f"Reliability (Brier {test['brier']:.3f} vs {test['brier_reference']:.3f} base rate)")
    return _save(fig, path or OUT / "backtest.png")


def _save(fig, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return path
