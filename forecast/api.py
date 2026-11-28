"""Public entry points: run a forecast, evaluate proposed changes, rank fixes, size a facility.

All functions accept either an `as_of` date (data loaded through app.db) or ready-made `inputs`
(from forecast.inputs.build_inputs, e.g. built from a fake snapshot in tests). Evaluations reuse the
same seed, so baseline and changed scenarios run on identical futures (common random numbers).
"""
from __future__ import annotations

import time
from datetime import date
from typing import Iterable

import numpy as np

from forecast import changes as C
from forecast import metrics as M
from forecast.config import DEFAULT, MODEL_VERSION, ForecastConfig, config_hash
from forecast.engine import SimOutput, simulate
from forecast.inputs import ForecastInputs, build_inputs
from forecast.results import ChangeEvaluation, ForecastResult


def _inputs(as_of, inputs, *, horizon_weeks, include_future_sales, extra_signals, config) -> ForecastInputs:
    if inputs is not None:
        return inputs
    cfg = config or DEFAULT
    if include_future_sales is not None and include_future_sales != cfg.include_future_sales:
        cfg = cfg.replace(include_future_sales=include_future_sales)
    return build_inputs(as_of or date.today(), horizon_weeks=horizon_weeks or cfg.horizon_weeks,
                        extra_signals=extra_signals, config=cfg)


def run_forecast(as_of: date | str | None = None, *, n: int | None = None, seed: int = 42,
                 changes: list[C.Lever] | None = None, horizon_weeks: int | None = None,
                 include_future_sales: bool | None = None, buffer: float = 0.0, save: bool = False,
                 extra_signals: list[dict] | None = None, config: ForecastConfig | None = None,
                 inputs: ForecastInputs | None = None, trigger: str = "manual",
                 return_sim: bool = False):
    """Simulate the next 13 weeks and summarise. Returns ForecastResult (and the SimOutput if asked)."""
    t0 = time.perf_counter()
    inp = _inputs(as_of, inputs, horizon_weeks=horizon_weeks, include_future_sales=include_future_sales,
                  extra_signals=extra_signals, config=config)
    if changes:
        inp = C.apply_all(inp, changes)
    cfg = inp.config
    n = n or cfg.n_sims
    sim = simulate(inp, n, seed)
    det = simulate(inp, 1, seed, deterministic=True)
    result = summarise(inp, sim, det, seed=seed, buffer=buffer, t0=t0)
    if save:
        result.run_id = save_result(result, trigger)
    return (result, sim, inp) if return_sim else result


def summarise(inp: ForecastInputs, sim: SimOutput, det: SimOutput | None, *, seed: int, buffer: float = 0.0,
              t0: float | None = None) -> ForecastResult:
    cfg = inp.config
    weekly = M.weekly_table(inp, sim, buffer)
    riskiest = M.riskiest_week(weekly)
    first = next((r["week"] for r in weekly if r["p_shortfall"] > cfg.risk_week_threshold), None)
    inv_drv, bill_drv = M.drivers(inp, sim)
    return ForecastResult(
        as_of=inp.as_of.isoformat(), n_sims=sim.n, seed=seed, config_hash=config_hash(cfg),
        model_version=MODEL_VERSION, runtime_ms=round((time.perf_counter() - t0) * 1000, 1) if t0 else 0.0,
        horizon_weeks=inp.horizon_weeks, start_balance=inp.start_balance, balance_date=inp.balance_date,
        credit_line=inp.credit_line, buffer=buffer, include_future_sales=cfg.include_future_sales,
        weekly=weekly, p_shortfall=round(float(sim.shortfall.mean()), 4), riskiest_week=riskiest,
        first_risky_week=first, gap=M.gap_profile(inp, sim), facility_needed=M.facility_needed(sim, cfg.shortfall_target),
        cvar_5=M.cvar(sim), expected_gap=round(M.expected_gap(sim), 2), drivers=inv_drv, outflow_drivers=bill_drv,
        spare_cash=M.spare_cash(inp, sim, cfg.shortfall_target),
        deterministic=M.deterministic_weekly(inp, det) if det is not None else [],
        daily=M.daily_bands(inp, sim, det),
        lateness=[{**m.describe(cfg), "customer": (inp.customers.get(cid) or {}).get("name")}
                  for cid, m in sorted(inp.models.items())],
        signals_applied=inp.signals_applied, warnings=inp.warnings, target=cfg.shortfall_target)


def save_result(result: ForecastResult, trigger: str = "manual") -> int:
    from app import db
    weekly = [{k: r[k] for k in ("week", "start", "end", "low_p10", "low_p50", "low_p90", "end_p50",
                                 "p_negative", "expected_inflow", "expected_outflow")} for r in result.weekly]
    run_id = db.save_forecast_run(trigger, result.n_sims, result.p_shortfall, result.riskiest_week, weekly)
    db.log_event("forecast", {"run_id": run_id, "as_of": result.as_of, "p_shortfall": result.p_shortfall,
                              "riskiest_week": result.riskiest_week, "config_hash": result.config_hash,
                              "model_version": result.model_version, "seed": result.seed})
    return run_id


# ----------------------------------------------------------------------------- evaluating changes

def _gap(sim: SimOutput, q: float) -> float | None:
    short = sim.shortfall
    if not short.any():
        return None
    return round(float(np.percentile(-sim.credit_line - sim.balance[short].min(axis=1), q)), 2)


def _evaluate(base_inp: ForecastInputs, base_sim: SimOutput, levers: list[C.Lever], n: int, seed: int,
              *, label: str | None = None, kind: str | None = None, is_plan: bool = False) -> ChangeEvaluation:
    after_inp = C.apply_all(base_inp, levers)
    after = simulate(after_inp, n, seed)
    W = base_inp.horizon_weeks
    pb, pa = float(base_sim.shortfall.mean()), float(after.shortfall.mean())
    wb = (base_sim.balance.reshape(n, W, 7).min(2) < -base_sim.credit_line).mean(0)
    wa = (after.balance.reshape(n, W, 7).min(2) < -after.credit_line).mean(0)
    cost = C.total_cost(after_inp, levers, after)
    removed = pb - pa
    gb, ga = M.expected_gap(base_sim), M.expected_gap(after)
    free = all(lv.free for lv in levers)
    notes = [n for lv in levers for n in ([lv.label(base_inp)] if not is_plan else [])]
    for lv in levers:
        if isinstance(lv, C.DeferBill):
            notes.append("needs supplier agreement")
        if isinstance(lv, C.Overdraft) and "above the current" in lv.label(base_inp):
            notes.append("overdraft above the bank's current limit: needs a bank conversation")
    return ChangeEvaluation(
        label=label or (levers[0].label(base_inp) if len(levers) == 1 else f"{len(levers)} changes"),
        kind=kind or (type(levers[0]).__name__ if len(levers) == 1 else "combined"),
        changes=[lv.describe() for lv in levers], free=free,
        needs_approval=any(lv.needs_approval for lv in levers) or cost > 0,
        notes=notes, p_shortfall_before=round(pb, 4), p_shortfall_after=round(pa, 4),
        risk_removed=round(removed, 4), risk_removed_rel=round(removed / pb, 4) if pb > 0 else 0.0,
        worst_week_p_before=round(float(wb.max()), 4), worst_week_p_after=round(float(wa.max()), 4),
        gap_p50_before=_gap(base_sim, 50), gap_p50_after=_gap(after, 50),
        gap_p90_before=_gap(base_sim, 90), gap_p90_after=_gap(after, 90),
        expected_cost=cost, cost_per_pp=round(cost / (removed * 100), 2) if removed >= 0.0005 else None,
        is_plan=is_plan, meets_target=pa <= base_inp.config.shortfall_target,
        expected_gap_before=round(gb, 2), expected_gap_after=round(ga, 2), gap_reduction=round(gb - ga, 2))


def evaluate_changes(as_of: date | str | None = None, changes: list[C.Lever] | C.Lever = (), *,
                     n: int | None = None, seed: int = 42, inputs: ForecastInputs | None = None,
                     config: ForecastConfig | None = None, extra_signals: list[dict] | None = None) -> ChangeEvaluation:
    """Before/after risk and cost of applying `changes` together, on the same simulated futures."""
    levers = [changes] if isinstance(changes, C.Lever) else list(changes)
    inp = _inputs(as_of, inputs, horizon_weeks=None, include_future_sales=None, extra_signals=extra_signals,
                  config=config)
    n = n or inp.config.n_sims
    return _evaluate(inp, simulate(inp, n, seed), levers, n, seed)


def candidate_fixes(inp: ForecastInputs, base_sim: SimOutput) -> tuple[list[C.Lever], list[C.Lever]]:
    """(free, paid) candidate levers generated from the current situation."""
    H = inp.horizon_days
    free: list[C.Lever] = [C.MoveBillToDueDate(b.bill_id) for b in inp.bills
                           if b.bill_id is not None and b.is_movable and 0 < b.day < b.due_day and b.day <= H]
    free += [C.SendReminder(i.invoice_id) for i in inp.invoices
             if i.kind == "open" and i.forced_day is None and i.status != "disputed" and i.due_day <= 14]
    inv_drv, _ = M.drivers(inp, base_sim, top=10)
    pct = float(next((f.get("fee_pct") for f in inp.credit_facilities if f.get("type") == "early_payment_discount"), 0.02) or 0.02)
    open_ids = {i.invoice_id for i in inp.invoices if i.kind == "open" and i.forced_day is None and i.status != "disputed"}
    at_risk = [d["invoice_id"] for d in inv_drv if d["invoice_id"] in open_ids][:3]
    paid: list[C.Lever] = [C.EarlyPaymentDiscount(iid, pct=pct) for iid in at_risk]
    if any(f.get("type") == "overdraft" for f in inp.credit_facilities):
        paid.append(C.Overdraft())
    biggest = sorted((i for i in inp.invoices if i.invoice_id in open_ids), key=lambda i: -i.amount)[:3]
    paid += [C.InvoiceFinance([i.invoice_id]) for i in biggest]
    return free, paid


def rank_fixes(as_of: date | str | None = None, *, n: int | None = None, seed: int = 42, target: float | None = None,
               inputs: ForecastInputs | None = None, config: ForecastConfig | None = None,
               extra_signals: list[dict] | None = None) -> list[ChangeEvaluation]:
    """Evaluate every sensible fix plus a greedy combined plan.

    Plan: apply all free fixes, then repeatedly add the paid option with the lowest cost per point of
    risk removed until P(shortfall) <= target; if the pool runs out, size an overdraft to close the
    rest (flagged if above the bank's current limit). Returned: the plan first, then free fixes by
    risk removed, then paid fixes by risk removed per dollar.
    """
    inp = _inputs(as_of, inputs, horizon_weeks=None, include_future_sales=None, extra_signals=extra_signals,
                  config=config)
    cfg = inp.config
    target = cfg.shortfall_target if target is None else target
    n = n or cfg.n_sims
    base = simulate(inp, n, seed)
    free, paid = candidate_fixes(inp, base)
    evals_free = [_evaluate(inp, base, [lv], n, seed) for lv in free]
    evals_paid = [_evaluate(inp, base, [lv], n, seed) for lv in paid]

    plan: list[C.Lever] = list(free)
    steps = [{"step": "all free fixes", "levers": len(free)}]
    current_inp = C.apply_all(inp, plan)
    current = simulate(current_inp, n, seed)
    pool = [lv for lv in paid if not isinstance(lv, C.Overdraft)]
    while current.shortfall.mean() > target and pool:
        trials = [(lv, _evaluate(current_inp, current, [lv], n, seed)) for lv in pool]
        trials = [(lv, e) for lv, e in trials if e.risk_removed > 0.001 or e.gap_reduction > 1.0]
        if not trials:
            break
        # cheapest per point of risk removed; when risk is saturated (~100%) no single option moves P,
        # so fall back to the cheapest per $ of expected shortfall removed.
        lv, e = min(trials, key=lambda t: (t[1].cost_per_pp is None,
                                           t[1].cost_per_pp if t[1].cost_per_pp is not None
                                           else t[1].expected_cost / max(t[1].gap_reduction, 1e-9)))
        plan.append(lv)
        pool.remove(lv)
        current_inp = lv.apply(current_inp)
        current = simulate(current_inp, n, seed)
        steps.append({"step": lv.label(inp), "p_shortfall_after": round(float(current.shortfall.mean()), 4),
                      "cost": e.expected_cost})
    if current.shortfall.mean() > target:
        size = _size_overdraft(current, target)
        if size > 0:
            od = C.Overdraft(limit=float(np.ceil(size / 1000) * 1000))
            plan.append(od)
            current_inp = od.apply(current_inp)
            steps.append({"step": od.label(inp), "p_shortfall_after": target})
    plan_eval = _evaluate(inp, base, plan, n, seed, label="Recommended plan", kind="plan", is_plan=True)
    plan_eval.steps = steps
    plan_eval.notes = [lv.label(inp) for lv in plan]
    evals_free.sort(key=lambda e: (-e.risk_removed, -e.gap_reduction))
    evals_paid.sort(key=lambda e: (-(e.risk_removed / e.expected_cost if e.expected_cost > 0 else e.risk_removed * 1e9),
                                   -(e.gap_reduction / e.expected_cost if e.expected_cost > 0 else e.gap_reduction)))
    return [plan_eval] + evals_free + evals_paid


def _size_overdraft(sim: SimOutput, target: float) -> float:
    """Smallest EXTRA line on top of sim.credit_line with P(min balance < -(line+extra)) <= target (bisection)."""
    m = sim.min_balance + sim.credit_line
    lo, hi = 0.0, max(0.0, -float(m.min())) + 1.0
    if (m < 0).mean() <= target:
        return 0.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if (m < -mid).mean() <= target:
            hi = mid
        else:
            lo = mid
    return round(hi, 2)


def size_facility(as_of: date | str | None = None, kind: str = "overdraft", target: float | None = None, *,
                  n: int | None = None, seed: int = 42, inputs: ForecastInputs | None = None,
                  config: ForecastConfig | None = None, extra_signals: list[dict] | None = None) -> dict:
    """Smallest overdraft limit (or invoice-finance package) that brings P(shortfall) under target."""
    inp = _inputs(as_of, inputs, horizon_weeks=None, include_future_sales=None, extra_signals=extra_signals,
                  config=config)
    cfg = inp.config
    target = cfg.shortfall_target if target is None else target
    n = n or cfg.n_sims
    base = simulate(inp, n, seed)
    fac = next((f for f in inp.credit_facilities if f.get("type") == kind), {}) or {}
    if kind == "overdraft":
        size = _size_overdraft(base, target)
        limit = float(np.ceil(size / 1000) * 1000) if size > 0 else 0.0
        ev = _evaluate(inp, base, [C.Overdraft(limit=limit)], n, seed)
        return {"kind": kind, "size": limit, "exact_size": size, "target": target,
                "p_shortfall_before": ev.p_shortfall_before, "p_shortfall_after": ev.p_shortfall_after,
                "expected_cost": ev.expected_cost, "annual_rate": fac.get("annual_rate"),
                "existing_limit": fac.get("limit_amount"),
                "within_existing_limit": fac.get("limit_amount") is not None and limit <= float(fac["limit_amount"])}
    if kind == "invoice_finance":
        open_inv = sorted((i for i in inp.invoices if i.kind == "open" and i.forced_day is None
                           and i.status != "disputed" and i.amount > 0), key=lambda i: -i.amount)
        chosen: list[int] = []
        ev = None
        for inv in open_inv:
            chosen.append(inv.invoice_id)
            ev = _evaluate(inp, base, [C.InvoiceFinance(list(chosen))], n, seed)
            if ev.p_shortfall_after <= target:
                break
        advanced = sum(inp.invoice(i).amount for i in chosen) * 0.85
        return {"kind": kind, "invoices": [inp.invoice(i).invoice_number for i in chosen], "advance": round(advanced, 2),
                "target": target, "p_shortfall_before": ev.p_shortfall_before if ev else None,
                "p_shortfall_after": ev.p_shortfall_after if ev else None, "expected_cost": ev.expected_cost if ev else 0.0,
                "existing_limit": fac.get("limit_amount"),
                "within_existing_limit": fac.get("limit_amount") is not None and advanced <= float(fac["limit_amount"]),
                "meets_target": bool(ev and ev.p_shortfall_after <= target)}
    raise ValueError("kind must be 'overdraft' or 'invoice_finance'")


def iter_levers(levers: Iterable[C.Lever], inputs: ForecastInputs) -> list[str]:
    return [lv.label(inputs) for lv in levers]
