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
from forecast import gaps as G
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
    result.runtime_ms = round((time.perf_counter() - t0) * 1000, 1)
    if save:
        result.run_id = save_result(result, trigger)
    return (result, sim, inp) if return_sim else result


def summarise(inp: ForecastInputs, sim: SimOutput, det: SimOutput | None, *, seed: int, buffer: float = 0.0,
              t0: float | None = None) -> ForecastResult:
    cfg = inp.config
    daily = M.daily_table(inp, sim, buffer)
    weekly = M.weekly_table(inp, sim, buffer, daily=daily)
    riskiest = M.riskiest_week(weekly)
    first = next((r["week"] for r in weekly if r["p_shortfall"] > cfg.risk_week_threshold), None)
    inv_drv, bill_drv = M.drivers(inp, sim)
    p91 = round(float(sim.shortfall.mean()), 4)
    rd = M.riskiest_day(daily)
    fd = next((r for r in daily if r["p_shortfall"] > cfg.risk_threshold), None)
    pick = lambda r: {k: r[k] for k in ("day", "date", "weekday", "p_negative", "p_shortfall", "p50", "p10")} if r else None
    needs = p91 > cfg.risk_threshold
    return ForecastResult(
        as_of=inp.as_of.isoformat(), n_sims=sim.n, seed=seed, config_hash=config_hash(cfg),
        model_version=MODEL_VERSION, runtime_ms=0.0,
        horizon_weeks=inp.horizon_weeks, start_balance=inp.start_balance, balance_date=inp.balance_date,
        credit_line=inp.credit_line, buffer=buffer, include_future_sales=cfg.include_future_sales,
        weekly=weekly, p_shortfall=p91, riskiest_week=riskiest,
        first_risky_week=first, gap=M.gap_profile(inp, sim), facility_needed=M.facility_needed(sim, cfg.shortfall_target),
        cvar_5=M.cvar(sim), expected_gap=round(M.expected_gap(sim), 2), drivers=inv_drv, outflow_drivers=bill_drv,
        spare_cash=M.spare_cash(inp, sim, cfg.shortfall_target),
        deterministic=M.deterministic_weekly(inp, det) if det is not None else [],
        daily_bands=M.daily_bands(inp, sim, det),
        lateness=[{**m.describe(cfg), "customer": (inp.customers.get(cid) or {}).get("name")}
                  for cid, m in sorted(inp.models.items())],
        signals_applied=inp.signals_applied, warnings=inp.warnings, target=cfg.shortfall_target,
        daily=daily, p_shortfall_91d=p91, p_negative_91d=round(float((sim.min_balance < 0).mean()), 4),
        riskiest_day=pick(rd), first_risky_day=pick(fd), risk_threshold=cfg.risk_threshold,
        needs_action=needs, action="act" if needs else "monitor",
        gaps=G.find_gaps(inp, sim, daily) if needs else [])   # no day can exceed the threshold when p91 doesn't


def forecast_record(result: ForecastResult, trigger: str = "manual") -> dict:
    """Serialize the forecast for the database and the analyst handoff."""
    weekly = [{k: r[k] for k in ("week", "start", "end", "low_p10", "low_p50", "low_p90", "end_p50",
                                 "p_negative", "p_shortfall", "expected_inflow", "expected_outflow")} for r in result.weekly]
    details = {"as_of": result.as_of, "p_shortfall_91d": result.p_shortfall_91d, "needs_action": result.needs_action,
               "credit_line": result.credit_line,
               "riskiest_day": result.riskiest_day, "first_risky_day": result.first_risky_day,
               "risk_threshold": result.risk_threshold, "gaps": result.gaps,
               "daily": [{k: v for k, v in r.items() if k != "event_items"} for r in result.daily]}
    return {"trigger": trigger, "n_simulations": result.n_sims, "shortfall_probability": result.p_shortfall,
            "worst_week": result.riskiest_week, "weekly_summary": weekly, "details": details}


def save_result(result: ForecastResult, trigger: str = "manual") -> int:
    from app import db

    run_id = db.save_forecast_run(**forecast_record(result, trigger))
    db.log_event("forecast", {"run_id": run_id, "as_of": result.as_of, "p_shortfall": result.p_shortfall,
                              "riskiest_week": result.riskiest_week, "riskiest_day": (result.riskiest_day or {}).get("date"),
                              "needs_action": result.needs_action, "n_gaps": len(result.gaps),
                              "config_hash": result.config_hash, "model_version": result.model_version,
                              "seed": result.seed})
    return run_id


# ----------------------------------------------------------------------------- evaluating changes

def _gap(sim: SimOutput, q: float) -> float | None:
    short = sim.shortfall
    if not short.any():
        return None
    return round(float(np.percentile(-sim.credit_line - sim.balance[short].min(axis=1), q)), 2)


def _touches(levers: list[C.Lever]) -> dict:
    inv, bills = [], []
    for lv in levers:
        d = lv.describe()
        if d.get("invoice_id") is not None:
            inv.append(d["invoice_id"])
        inv += list(d.get("invoice_ids") or [])
        if d.get("bill_id") is not None:
            bills.append(d["bill_id"])
    return {"invoice_ids": sorted(set(inv)), "bill_ids": sorted(set(bills)),
            "levers": sorted({type(lv).__name__ for lv in levers})}


def _days_below(sim: SimOutput) -> float:
    return float((sim.balance < -sim.credit_line).sum(axis=1).mean())


def _evaluate(base_inp: ForecastInputs, base_sim: SimOutput, levers: list[C.Lever], n: int, seed: int,
              *, label: str | None = None, kind: str | None = None, is_plan: bool = False,
              windows: list[dict] | None = None,
              prepared: tuple[ForecastInputs, SimOutput] | None = None) -> ChangeEvaluation:
    if prepared is None:
        after_inp = C.apply_all(base_inp, levers)
        after = simulate(after_inp, n, seed) if levers else base_sim
    else:
        after_inp, after = prepared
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
    if windows is None:
        windows = G.find_gaps(base_inp, base_sim)
    per_gap = []
    for g in windows:
        before, aft = G.window_stats(base_sim, g["start_day"], g["end_day"]), G.window_stats(after, g["start_day"], g["end_day"])
        per_gap.append({"id": g["id"], "start": g["start"], "end": g["end"], "before": before, "after": aft,
                        "risk_removed": round(before["p_negative"] - aft["p_negative"], 4),
                        "shortfall_removed": round(before["expected_shortfall"] - aft["expected_shortfall"], 2),
                        "closed": aft["p_negative"] <= base_inp.config.risk_threshold})
    effect = f"91-day risk {pb:.0%} -> {pa:.0%}" + "".join(
        f"; {g['start'][5:]}..{g['end'][5:]}: {g['before']['p_negative']:.0%} -> {g['after']['p_negative']:.0%}, "
        f"avg shortfall ${g['before']['expected_shortfall']:,.0f} -> ${g['after']['expected_shortfall']:,.0f}"
        + (" (closed)" if g["closed"] else "") for g in per_gap) + (f"; expected cost ${cost:,.0f}" if cost else "")
    if not levers:
        label, kind = label or "Do nothing", kind or "baseline"
    return ChangeEvaluation(
        label=label or (levers[0].label(base_inp) if len(levers) == 1 else f"{len(levers)} changes"),
        kind=kind or (type(levers[0]).__name__ if len(levers) == 1 else "combined"),
        changes=[lv.describe() for lv in levers], free=free,
        needs_approval=_needs_approval(base_inp, levers),
        notes=notes, p_shortfall_before=round(pb, 4), p_shortfall_after=round(pa, 4),
        risk_removed=round(removed, 4), risk_removed_rel=round(removed / pb, 4) if pb > 0 else 0.0,
        worst_week_p_before=round(float(wb.max()), 4), worst_week_p_after=round(float(wa.max()), 4),
        gap_p50_before=_gap(base_sim, 50), gap_p50_after=_gap(after, 50),
        gap_p90_before=_gap(base_sim, 90), gap_p90_after=_gap(after, 90),
        expected_cost=cost, cost_per_pp=round(cost / (removed * 100), 2) if removed >= 0.0005 else None,
        is_plan=is_plan, meets_target=pa <= base_inp.config.shortfall_target,
        expected_gap_before=round(gb, 2), expected_gap_after=round(ga, 2), gap_reduction=round(gb - ga, 2),
        is_baseline=not levers, p_shortfall_91d_before=round(pb, 4), p_shortfall_91d_after=round(pa, 4),
        expected_days_below_before=round(_days_below(base_sim), 2), expected_days_below_after=round(_days_below(after), 2),
        gaps=per_gap, touches=_touches(levers), expected_effect=effect)


def _needs_approval(inp: ForecastInputs, levers: list[C.Lever]) -> bool:
    """Owner approval per the guardrail policy (config/guardrails.json): free fixes and reminders are
    automatic, small discounts are automatic within limits, borrowing and anything else needs the owner.
    (Weekly budgets and reminder frequency are checked again when the action is executed.)"""
    from app import guardrails
    policy = guardrails.load_policy()
    for lv in levers:
        d = lv.describe()
        amount = inp.invoice(d["invoice_id"]).amount if d.get("invoice_id") is not None else None
        if guardrails.lever_needs_approval(d, amount, policy):
            return True
    return False


def evaluate_changes(as_of: date | str | None = None, changes: list[C.Lever] | C.Lever = (), *,
                     n: int | None = None, seed: int = 42, inputs: ForecastInputs | None = None,
                     config: ForecastConfig | None = None, extra_signals: list[dict] | None = None) -> ChangeEvaluation:
    """Before/after risk and cost of applying `changes` together, on the same simulated futures."""
    levers = [changes] if isinstance(changes, C.Lever) else list(changes)
    inp = _inputs(as_of, inputs, horizon_weeks=None, include_future_sales=None, extra_signals=extra_signals,
                  config=config)
    n = n or inp.config.n_sims
    return _evaluate(inp, simulate(inp, n, seed), levers, n, seed)


def compare_forecast(inputs: ForecastInputs, baseline: ForecastResult, base_sim: SimOutput,
                     changes: list[C.Lever]) -> tuple[ChangeEvaluation, ForecastResult]:
    """Compare a plan and summarize its daily risk using one new simulation."""
    adjusted = C.apply_all(inputs, changes) if changes else inputs
    after = simulate(adjusted, base_sim.n, base_sim.seed) if changes else base_sim
    comparison = _evaluate(inputs, base_sim, changes, base_sim.n, base_sim.seed,
                           windows=baseline.gaps, prepared=(adjusted, after))
    result = summarise(adjusted, after, None, seed=base_sim.seed) if changes else baseline
    return comparison, result


def candidate_fixes(inp: ForecastInputs, base_sim: SimOutput, gaps: list[dict] | None = None
                    ) -> tuple[list[C.Lever], list[C.Lever]]:
    """(free, paid) candidate levers: first those aimed at each gap's causes, then general ones."""
    H = inp.horizon_days
    gaps = G.find_gaps(inp, base_sim) if gaps is None else gaps
    open_ids = {i.invoice_id for i in inp.invoices if i.kind == "open" and i.forced_day is None and i.status != "disputed"}
    free: list[C.Lever] = []
    paid: list[C.Lever] = []
    pct = float(next((f.get("fee_pct") for f in inp.credit_facilities if f.get("type") == "early_payment_discount"), 0.02) or 0.02)
    aimed_inv: list[int] = []
    for g in gaps:                                                    # aimed at the causes, gap by gap
        for c in g["causes"]:
            if c["type"] == "outflow" and c.get("fix") == "MoveBillToDueDate":
                free.append(C.MoveBillToDueDate(c["bill_id"]))
            elif c["type"] == "inflow" and c["invoice_id"] in open_ids and c["invoice_id"] not in aimed_inv:
                aimed_inv.append(c["invoice_id"])
    free += [C.SendReminder(i) for i in aimed_inv]
    paid += [C.EarlyPaymentDiscount(i, pct=pct) for i in aimed_inv[:3]]
    paid += [C.InvoiceFinance([i]) for i in sorted(aimed_inv, key=lambda i: -inp.invoice(i).amount)[:3]]
    # general candidates (also covers the no-gap case)
    free += [C.MoveBillToDueDate(b.bill_id) for b in inp.bills
             if b.bill_id is not None and b.is_movable and 0 < b.day < b.due_day and b.day <= H]
    free += [C.SendReminder(i.invoice_id) for i in inp.invoices
             if i.invoice_id in open_ids and i.due_day <= 14]
    inv_drv, _ = M.drivers(inp, base_sim, top=10)
    at_risk = [d["invoice_id"] for d in inv_drv if d["invoice_id"] in open_ids][:3]
    paid += [C.EarlyPaymentDiscount(iid, pct=pct) for iid in at_risk]
    if any(f.get("type") == "overdraft" for f in inp.credit_facilities):
        paid.append(C.Overdraft())
    biggest = sorted((i for i in inp.invoices if i.invoice_id in open_ids), key=lambda i: -i.amount)[:3]
    paid += [C.InvoiceFinance([i.invoice_id]) for i in biggest]

    def dedupe(levers):
        seen, out = set(), []
        for lv in levers:
            key = repr(lv.describe())
            if key not in seen:
                seen.add(key)
                out.append(lv)
        return out
    return dedupe(free), dedupe(paid)


def _rank_key(e: ChangeEvaluation) -> tuple:
    """Remaining 91-day risk (to the nearest point), then cost, then gap depth ($), then days below the line."""
    return (round(e.p_shortfall_after, 2), round(e.expected_cost, 2), e.expected_gap_after, e.expected_days_below_after)


def rank_fixes(as_of: date | str | None = None, *, n: int | None = None, seed: int = 42, target: float | None = None,
               inputs: ForecastInputs | None = None, config: ForecastConfig | None = None,
               extra_signals: list[dict] | None = None) -> list[ChangeEvaluation]:
    """Evaluate fixes aimed at each gap, combinations, and a greedy plan, all on identical futures.

    Rows: "Do nothing" (baseline), each single fix, "All free fixes", "All free fixes + <paid option>"
    for every paid option, and the greedy plan (free fixes, then the paid option, including the bank's
    existing overdraft, with the lowest cost per point of risk removed until P(shortfall) <= target;
    if still above, the plan's overdraft limit is raised to close the rest, flagged if above the
    bank's limit). Every row reports before/after for each baseline gap.
    Sorted by remaining 91-day risk (nearest point), then cost, then average shortfall ($), then days
    below the line; `rank` is set from 1. Find the plan with `is_plan`, the baseline with `is_baseline`.
    """
    inp = _inputs(as_of, inputs, horizon_weeks=None, include_future_sales=None, extra_signals=extra_signals,
                  config=config)
    cfg = inp.config
    target = cfg.shortfall_target if target is None else target
    n = n or cfg.n_sims
    base = simulate(inp, n, seed)
    gaps = G.find_gaps(inp, base)
    ev = lambda base_inp, base_sim, levers, **kw: _evaluate(base_inp, base_sim, levers, n, seed, windows=gaps, **kw)
    free, paid = candidate_fixes(inp, base, gaps)
    rows = [ev(inp, base, [])]
    rows += [ev(inp, base, [lv]) for lv in free]
    rows += [ev(inp, base, [lv]) for lv in paid]
    if len(free) > 1:
        rows.append(ev(inp, base, list(free), label="All free fixes", kind="combined"))
    for lv in paid:
        rows.append(ev(inp, base, list(free) + [lv], label=f"All free fixes + {lv.label(inp)}", kind="combined"))

    plan: list[C.Lever] = list(free)
    steps = [{"step": "all free fixes", "levers": len(free)}]
    current_inp = C.apply_all(inp, plan)
    current = simulate(current_inp, n, seed)
    pool = list(paid)                       # incl. the bank's existing overdraft: often the cheapest option
    while current.shortfall.mean() > target and pool:
        trials = [(lv, _evaluate(current_inp, current, [lv], n, seed, windows=gaps)) for lv in pool]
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
        extra = _size_overdraft(current, target)
        if extra > 0:
            # one overdraft in the plan: raise the existing one's limit instead of stacking a second
            have = [lv for lv in plan if isinstance(lv, C.Overdraft)]
            base_limit = sum(lv._params(inp)[0] for lv in have)
            plan = [lv for lv in plan if not isinstance(lv, C.Overdraft)]
            od = C.Overdraft(limit=float(np.ceil((base_limit + extra) / 1000) * 1000))
            plan.append(od)
            steps.append({"step": od.label(inp), "p_shortfall_after": target})
    plan_eval = ev(inp, base, plan, label="Recommended plan", kind="plan", is_plan=True)
    plan_eval.steps = steps
    plan_eval.notes = [lv.label(inp) for lv in plan]
    rows.append(plan_eval)
    rows.sort(key=_rank_key)
    for k, r in enumerate(rows, start=1):
        r.rank = k
    return rows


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
