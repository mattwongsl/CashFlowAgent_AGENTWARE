"""Walk-forward backtest: would the forecast have been right, using only what was known each day?

For each as_of from `start` to `end` (step `step_days`), inside the seeded history:
  1. build the forecast from get_snapshot(as_of) and as-of history ONLY, with future sales simulated
     exactly like the live forecast (the real future invoices are never fed in);
  2. compare with what actually happened next: the real daily bank balance.
     Owner dividends / shareholder loans are discretionary and not forecast, so they are added
     back to the actual balance ("operating balance");
  3. score: band coverage (p10-p90 should hold ~80% of outcomes, p5-p95 ~90%), median error by
     forecast week, Brier score + reliability table for "lowest balance in week k below X", and
     whether actual invoice payment dates fall inside the simulated 80% interval.

Scoring is the ONLY place in the engine that reads data after as_of, and it never feeds back into
a forecast. Tuning must use the first half of the dates only; the second half is the honest test.
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

import numpy as np

from forecast.config import DEFAULT, MODEL_VERSION, ForecastConfig, config_hash
from forecast.engine import simulate
from forecast.inputs import _d, build_inputs

Row = dict[str, Any]
BUCKETS = [0.0, 0.05, 0.2, 0.4, 0.6, 0.8, 0.95, 1.0001]


@dataclass
class BacktestReport:
    start: str
    end: str
    step_days: int
    n_sims: int
    config_hash: str
    model_version: str
    split_date: str
    buffers: list[float]
    periods: dict[str, Row]               # "all", "tuning_half", "test_half"
    per_date: list[Row] = field(default_factory=list)
    runtime_s: float = 0.0

    def to_dict(self) -> Row:
        return asdict(self)

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=1, default=str))
        return path

    def summary_lines(self) -> list[str]:
        out = []
        for name, p in self.periods.items():
            if not p.get("n_dates"):
                continue
            out.append(f"{name:12} dates={p['n_dates']:>2}  p10-p90 coverage={p['coverage_80']:.0%} (target 80%)  "
                       f"p5-p95={p['coverage_90']:.0%} (target 90%)  MAE wk1={p['mae_by_week'][0]:,.0f} "
                       f"wk13={p['mae_by_week'][-1]:,.0f}  Brier={p['brier']:.3f} (base rate {p['brier_reference']:.3f})  "
                       f"invoice dates in 80% interval={p['invoice_coverage_80']:.0%}")
        return out


def load_actuals() -> Row:
    """Real outcomes for scoring (reads the whole history through app.db)."""
    from app import db
    bal = {r["date"]: r["balance"] for r in db.get_bank_balance_history(days=4000, as_of=date.today() + timedelta(days=3650))}
    owner = [t for t in db.get_bank_transactions() if "SHAREHOLDER" in (t.get("description") or "").upper()]
    invoices = {r["id"]: r for r in db.iter_table("invoices", "id, paid_date, status")}
    return {"balance": bal, "owner_tx": owner, "invoices": invoices}


def _actual_daily(actuals: Row, as_of: date, H: int) -> np.ndarray | None:
    out = []
    for d in range(1, H + 1):
        day = (as_of + timedelta(days=d)).isoformat()
        if day not in actuals["balance"]:
            return None
        adj = -sum(float(t["amount"]) for t in actuals["owner_tx"] if as_of.isoformat() < str(t["date"]) <= day)
        out.append(float(actuals["balance"][day]) + adj)
    return np.array(out)


def _period_stats(rows: list[Row], buffers: list[float]) -> Row:
    if not rows:
        return {"n_dates": 0}
    inside80 = np.array([r["inside80"] for r in rows])
    inside90 = np.array([r["inside90"] for r in rows])
    err = np.array([r["abs_err"] for r in rows])
    bias = np.array([r["bias"] for r in rows])
    preds = np.concatenate([r["pred"] for r in rows])
    obs = np.concatenate([r["obs"] for r in rows])
    base = obs.mean() if len(obs) else 0.0
    rel = []
    for lo, hi in zip(BUCKETS, BUCKETS[1:]):
        m = (preds >= lo) & (preds < hi)
        if m.any():
            rel.append({"bucket": f"{lo:.2f}-{min(hi, 1):.2f}", "n": int(m.sum()),
                        "mean_predicted": round(float(preds[m].mean()), 3), "observed": round(float(obs[m].mean()), 3)})
    inv_in = [x for r in rows for x in r["inv_inside"]]
    return {"n_dates": len(rows),
            "coverage_80": round(float(inside80.mean()), 3), "coverage_90": round(float(inside90.mean()), 3),
            "coverage_80_by_week": [round(float(x), 3) for x in inside80.mean(axis=0)],
            "coverage_90_by_week": [round(float(x), 3) for x in inside90.mean(axis=0)],
            "mae_by_week": [round(float(x), 0) for x in err.mean(axis=0)],
            "bias_by_week": [round(float(x), 0) for x in bias.mean(axis=0)],
            "brier": round(float(np.mean((preds - obs) ** 2)), 4),
            "brier_reference": round(float(np.mean((base - obs) ** 2)), 4),
            "observed_rate": round(float(base), 3), "reliability": rel,
            "invoice_coverage_80": round(float(np.mean(inv_in)), 3) if inv_in else None,
            "n_invoices_scored": len(inv_in)}


def backtest(start: date | str, end: date | str, step_days: int = 7, horizon_weeks: int = 13, n: int = 2000,
             *, seed: int = 42, config: ForecastConfig | None = None, buffers: list[float] | None = None,
             split_date: date | str | None = None, actuals: Row | None = None,
             snapshot_loader: Callable[[date], Row] | None = None, progress: bool = False) -> BacktestReport:
    """Walk-forward backtest. `snapshot_loader(as_of)` can supply cached snapshots (tests/tuning)."""
    t0 = time.perf_counter()
    cfg = (config or DEFAULT).replace(horizon_weeks=horizon_weeks)
    start, end = _d(start), _d(end)
    actuals = actuals or load_actuals()
    H = 7 * horizon_weeks
    dates = []
    d = start
    while d <= end:
        dates.append(d)
        d += timedelta(days=step_days)
    split = _d(split_date) if split_date else dates[len(dates) // 2]

    raw = []
    for as_of in dates:
        actual = _actual_daily(actuals, as_of, H)
        if actual is None:
            continue
        snap = snapshot_loader(as_of) if snapshot_loader else None
        inp = build_inputs(as_of, snapshot=snap, signals=[] if snap is not None else None, config=cfg)
        sim = simulate(inp, n, seed)
        raw.append((as_of, inp, sim, actual))
        if progress:
            print(f"  backtest {as_of}: P(shortfall)={sim.shortfall.mean():.2f}", flush=True)

    if buffers is None:
        lows = np.concatenate([a.reshape(horizon_weeks, 7).min(axis=1) for _, _, _, a in raw]) if raw else np.array([0])
        buffers = sorted({float(np.round(np.quantile(lows, q) / 5000) * 5000) for q in (0.1, 0.25, 0.5)})

    rows = []
    for as_of, inp, sim, actual in raw:
        end_sim = sim.balance[:, 6::7]
        end_act = actual[6::7]
        p = np.percentile(end_sim, [5, 10, 50, 90, 95], axis=0)
        low_sim = sim.balance.reshape(n, horizon_weeks, 7).min(axis=2)
        low_act = actual.reshape(horizon_weeks, 7).min(axis=1)
        pred = np.concatenate([(low_sim < b).mean(axis=0) for b in buffers])
        obs = np.concatenate([(low_act < b).astype(float) for b in buffers])
        inv_inside = []
        for inv in inp.invoices:
            if inv.kind != "open" or inv.key not in sim.invoice_days:
                continue
            real = actuals["invoices"].get(inv.invoice_id, {}).get("paid_date")
            real_day = (_d(real) - as_of).days if real else H + 1
            real_day = min(max(real_day, 1), H + 1)
            lo, hi = np.percentile(sim.invoice_days[inv.key], [10, 90])
            inv_inside.append(bool(lo <= real_day <= hi))
        rows.append({"as_of": as_of.isoformat(), "half": "tuning_half" if as_of < split else "test_half",
                     "inside80": (end_act >= p[1]) & (end_act <= p[3]), "inside90": (end_act >= p[0]) & (end_act <= p[4]),
                     "abs_err": np.abs(p[2] - end_act), "bias": p[2] - end_act, "pred": pred, "obs": obs,
                     "inv_inside": inv_inside, "p50": p[2], "p10": p[1], "p90": p[3], "actual": end_act,
                     "p_shortfall": float(sim.shortfall.mean())})

    periods = {"all": _period_stats(rows, buffers),
               "tuning_half": _period_stats([r for r in rows if r["half"] == "tuning_half"], buffers),
               "test_half": _period_stats([r for r in rows if r["half"] == "test_half"], buffers)}
    per_date = [{"as_of": r["as_of"], "half": r["half"], "p_shortfall": round(r["p_shortfall"], 3),
                 "week13_p10": round(float(r["p10"][-1]), 0), "week13_p50": round(float(r["p50"][-1]), 0),
                 "week13_p90": round(float(r["p90"][-1]), 0), "week13_actual": round(float(r["actual"][-1]), 0),
                 "coverage_80": round(float(r["inside80"].mean()), 3)} for r in rows]
    return BacktestReport(start=start.isoformat(), end=end.isoformat(), step_days=step_days, n_sims=n,
                          config_hash=config_hash(cfg), model_version=MODEL_VERSION, split_date=split.isoformat(),
                          buffers=buffers, periods=periods, per_date=per_date,
                          runtime_s=round(time.perf_counter() - t0, 1))
