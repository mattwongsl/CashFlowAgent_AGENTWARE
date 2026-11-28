"""Command line for the forecast engine.

    python -m forecast.cli run      --as-of 2026-11-26 [--n 5000] [--seed 42] [--no-future-sales] [--save] [--charts] [--json out/forecast.json]
    python -m forecast.cli fixes    --as-of 2026-11-26 [--target 0.05] [--charts]
    python -m forecast.cli facility --as-of 2026-11-26 --kind overdraft|invoice_finance
    python -m forecast.cli backtest --start 2026-01-01 --end 2026-08-27 [--step 7]
    python -m forecast.cli replay   --from 2026-11-20 --to 2026-12-05

Signals not (yet) accepted by the email pipeline can be added for demos with --signal, repeatable:
    --signal promise:NB-24215:2027-01-21@2026-11-20      (type:invoice:promised_date@created_date)
    --signal remittance:NB-24216:2026-11-26@2026-11-25
    --signal dispute:NB-24218:934.28@2026-11-16          (disputed amount)
    --signal terms:13:75@2026-11-20                      (customer_id:terms_days)
Each one only counts from its created date on, so `replay` shows it arriving.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from forecast import api, charts
from forecast.backtest import backtest
from forecast.config import DEFAULT
from forecast.inputs import build_inputs


def parse_signal(text: str) -> dict:
    body, _, created = text.partition("@")
    parts = body.split(":")
    kind = parts[0].lower()
    sig = {"type": kind, "created_at": created or None, "source": "cli"}
    if kind == "terms":
        sig.update(customer_id=int(parts[1]), terms_days=int(parts[2]))
    else:
        sig["invoice_number"] = parts[1].upper()
        if len(parts) > 2 and parts[2]:
            if kind == "dispute":
                sig["disputed_amount"] = float(parts[2])
            else:
                sig["promised_date"] = parts[2]
        if len(parts) > 3 and parts[3]:
            sig["amount"] = float(parts[3])
    return sig


def money(x) -> str:
    if x is None:
        return "—"
    return f"{'-' if x < 0 else ''}${abs(x):,.0f}"


def print_forecast(r) -> None:
    print(f"\nForecast as of {r.as_of}  |  {r.n_sims:,} futures  |  seed {r.seed}  |  config {r.config_hash}  |  "
          f"{r.runtime_ms:,.0f} ms  |  start balance {money(r.start_balance)} ({r.balance_date})")
    print(f"{'wk':>3} {'dates':<23} {'low p10':>10} {'low p50':>10} {'low p90':>10} {'end p50':>10} "
          f"{'in (exp)':>10} {'out (exp)':>10} {'P(<0)':>6}")
    for w in r.weekly:
        flag = " ◀" if w["week"] == r.riskiest_week else ""
        print(f"{w['week']:>3} {w['start']} → {w['end'][5:]:<8} {money(w['low_p10']):>10} {money(w['low_p50']):>10} "
              f"{money(w['low_p90']):>10} {money(w['end_p50']):>10} {money(w['expected_inflow']):>10} "
              f"{money(w['expected_outflow']):>10} {w['p_shortfall']:>6.0%}{flag}")
    g = r.gap
    print(f"\nP(shortfall in {r.horizon_weeks} weeks) = {r.p_shortfall:.1%}   riskiest week = {r.riskiest_week}   "
          f"first week above {DEFAULT.risk_week_threshold:.0%} = {r.first_risky_week}")
    if g.get("depth_p50") is not None:
        print(f"gap if it happens: deepest p50 {money(g['depth_p50'])} / p90 {money(g['depth_p90'])}; "
              f"days below zero p50 {g['days_below_p50']:.0f} / p90 {g['days_below_p90']:.0f}; "
              f"first negative (median) {g['first_negative_date_p50']}")
    print(f"facility needed for P(shortfall) <= {r.target:.0%}: {money(r.facility_needed)}   CVaR(5%) lowest balance: "
          f"{money(r.cvar_5)}   average shortfall (all futures): {money(r.expected_gap)}")
    print("\ntop risk drivers (risk removed if paid on its due date):")
    for d in r.drivers:
        print(f"  {d['customer']:<28} {d['invoice_number']:<9} {money(d['amount']):>9}  due {d['due_date']}  "
              f"expected {d['expected_pay_date']:<13} typical {d['typical_days_late']:+.0f}d late  "
              f"-{d['risk_reduction'] * 100:.1f} pts, avg gap -{money(d['expected_gap_reduction'])}")
    print("biggest outflows (risk removed if the bill weren't there):")
    for b in r.outflow_drivers[:3]:
        print(f"  {b['category']:<20} {money(b['amount']):>9}  {b['pay_date']}  -{b['risk_reduction_if_absent'] * 100:.1f} pts, "
              f"avg gap -{money(b['expected_gap_reduction_if_absent'])}")
    sc = r.spare_cash
    print(f"\nspare cash (safe to spend, P <= {r.target:.0%} from then on): weeks 10–13 best {money(sc['weeks_10_13_amount'])} "
          f"on {sc['weeks_10_13_date']}; overall best {money(sc['best_amount'])} on {sc['best_date']}")
    for w in r.warnings:
        print(f"  note: {w}")
    if r.signals_applied:
        print(f"  signals applied: {r.signals_applied}")
    print("\n" + r.summary_text())


def print_fixes(evals) -> None:
    print(f"\n{'':2}{'fix':<78} {'P before':>8} {'P after':>8} {'removed':>8} {'avg gap -':>10} {'cost':>9} {'$/pt':>8}  approval")
    for e in evals:
        tag = "★" if e.is_plan else ("·" if e.free else "$")
        cpp = money(e.cost_per_pp) if e.cost_per_pp is not None else "—"
        print(f"{tag} {e.label[:78]:<78} {e.p_shortfall_before:>8.1%} {e.p_shortfall_after:>8.1%} "
              f"{e.risk_removed * 100:>7.1f}p {money(e.gap_reduction):>10} {money(e.expected_cost):>9} {cpp:>8}  "
              f"{'yes' if e.needs_approval else 'auto'}")
        if e.is_plan:
            for s in e.notes:
                print(f"      - {s}")
            print(f"      meets target: {e.meets_target}; gap p50 {money(e.gap_p50_before)} → {money(e.gap_p50_after)}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="python -m forecast.cli", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, as_of=True):
        if as_of:
            p.add_argument("--as-of", type=date.fromisoformat, default=date.today())
        p.add_argument("--n", type=int, default=None)
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--signal", action="append", default=[], help="extra signal (see top)")
        p.add_argument("--no-purchases", action="store_true",
                       help="don't estimate future material purchases (bills already received only; optimistic)")

    p = sub.add_parser("run"); common(p)
    p.add_argument("--no-future-sales", action="store_true")
    p.add_argument("--save", action="store_true")
    p.add_argument("--charts", action="store_true")
    p.add_argument("--json", default=None)
    p.add_argument("--buffer", type=float, default=0.0)
    p = sub.add_parser("fixes"); common(p)
    p.add_argument("--target", type=float, default=None)
    p.add_argument("--charts", action="store_true")
    p = sub.add_parser("facility"); common(p)
    p.add_argument("--kind", choices=("overdraft", "invoice_finance"), default="overdraft")
    p.add_argument("--target", type=float, default=None)
    p = sub.add_parser("backtest"); common(p, as_of=False)
    p.add_argument("--start", type=date.fromisoformat, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    p.add_argument("--step", type=int, default=7)
    p.add_argument("--json", default="out/backtest.json")
    p = sub.add_parser("replay"); common(p, as_of=False)
    p.add_argument("--from", dest="start", type=date.fromisoformat, required=True)
    p.add_argument("--to", dest="end", type=date.fromisoformat, required=True)
    a = ap.parse_args(argv)
    signals = [parse_signal(s) for s in a.signal]
    cfg = DEFAULT.replace(estimate_purchases=not a.no_purchases)

    if a.cmd == "run":
        r = api.run_forecast(a.as_of, n=a.n, seed=a.seed, include_future_sales=not a.no_future_sales,
                             buffer=a.buffer, save=a.save, extra_signals=signals, config=cfg)
        print_forecast(r)
        if a.save:
            print(f"saved forecast_runs.id = {r.run_id}")
        if a.json:
            Path(a.json).parent.mkdir(parents=True, exist_ok=True)
            Path(a.json).write_text(json.dumps(r.to_dict(), indent=1, default=str))
            print(f"wrote {a.json}")
        if a.charts:
            for path in (charts.fan_chart(r), charts.shortfall_bars(r), charts.drivers_chart(r)):
                print(f"chart: {path}")
    elif a.cmd == "fixes":
        inp = build_inputs(a.as_of, extra_signals=signals, config=cfg)
        evals = api.rank_fixes(inputs=inp, n=a.n, seed=a.seed, target=a.target)
        print_fixes(evals)
        if a.charts:
            from forecast.changes import Lever  # noqa: F401
            plan = evals[0]
            before = api.run_forecast(inputs=inp, n=a.n, seed=a.seed)
            levers = _levers_from(plan, inp)
            after = api.run_forecast(inputs=inp, n=a.n, seed=a.seed, changes=levers)
            print(f"chart: {charts.before_after(before, after)}")
    elif a.cmd == "facility":
        print(json.dumps(api.size_facility(a.as_of, a.kind, a.target, n=a.n, seed=a.seed, extra_signals=signals,
                                           config=cfg),
                         indent=1, default=str))
    elif a.cmd == "backtest":
        rep = backtest(a.start, a.end, a.step, n=a.n or 2000, seed=a.seed, progress=True, config=cfg)
        for line in rep.summary_lines():
            print(line)
        t = rep.periods["test_half"]
        if t.get("n_dates"):
            print("test half, by forecast week:")
            print("  coverage p10-p90:", " ".join(f"{x:.0%}" for x in t["coverage_80_by_week"]))
            print("  MAE of median   :", " ".join(f"{x / 1000:.0f}k" for x in t["mae_by_week"]))
            print("  bias            :", " ".join(f"{x / 1000:+.0f}k" for x in t["bias_by_week"]))
            print("  reliability     :", t["reliability"])
        print(f"saved {rep.save(a.json)}; chart {charts.backtest_chart(rep)}; {rep.runtime_s}s")
    elif a.cmd == "replay":
        print(f"{'as of':<11} {'bank data':<11} {'open inv':>8} {'signals':>7} {'P(short)':>9} {'riskiest':>8} "
              f"{'gap p50':>10} {'wk13 p50':>10}")
        d = a.start
        prev = None
        while d <= a.end:
            r, _sim, inp = api.run_forecast(d, n=a.n or 2000, seed=a.seed, extra_signals=signals, return_sim=True,
                                            config=cfg)
            inp_signals = len([s for s in r.signals_applied if "superseded" not in s])
            n_open = sum(1 for i in inp.invoices if i.kind == "open")
            delta = "" if prev is None else f"  ({(r.p_shortfall - prev) * 100:+.1f} pts)"
            print(f"{r.as_of:<11} {str(r.balance_date):<11} {n_open:>8} {inp_signals:>7} "
                  f"{r.p_shortfall:>9.1%} {str(r.riskiest_week):>8} {money(r.gap.get('depth_p50') and -r.gap['depth_p50']):>10} "
                  f"{money(r.weekly[-1]['end_p50']):>10}{delta}")
            prev = r.p_shortfall
            d += timedelta(days=1)


def _levers_from(plan, inputs):
    from forecast import changes as C
    out = []
    for c in plan.changes:
        c = dict(c)
        cls = getattr(C, c.pop("lever"))
        out.append(cls(**c))
    return out


if __name__ == "__main__":
    main()
