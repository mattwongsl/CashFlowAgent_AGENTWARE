"""Command line for the forecast engine.

    python -m forecast.cli run      --as-of 2026-11-26 [--n 5000] [--seed 42] [--no-future-sales] [--save] [--charts] [--json out/forecast.json]
    python -m forecast.cli daily    --as-of 2026-11-26          (all 91 days)
    python -m forecast.cli fixes    --as-of 2026-11-26 [--target 0.05] [--charts]
    python -m forecast.cli facility --as-of 2026-11-26 --kind overdraft|invoice_finance
    python -m forecast.cli backtest --start 2026-01-01 --end 2026-08-27 [--step 7]
    python -m forecast.cli replay   --from 2026-11-20 --to 2026-12-05

Signals not (yet) accepted by the email pipeline can be added for demos with --signal, repeatable:
    --signal promise:NB-24215:2027-01-21@2026-11-20      (type:invoice:promised_date@created_date)
    --signal remittance:NB-24216:2026-11-26@2026-11-25
    --signal dispute:NB-24218:934.28@2026-11-16          (disputed amount)
    --signal terms:13:75@2026-11-20                      (customer_id:terms_days)
    --signal insolvency:5@2026-11-28   --signal lost:1@2026-11-28          (customer_id)
    --signal price:raw_materials:0.12:2026-12-01@2026-11-28              (category:pct:effective date)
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
    elif kind in ("insolvency", "lost", "customer_lost"):
        sig.update(type="insolvency" if kind == "insolvency" else "customer_lost", customer_id=int(parts[1]))
        if len(parts) > 2 and parts[2]:
            sig["effective_date"] = parts[2]
    elif kind in ("price", "price_change"):
        sig.update(type="price_change", category=parts[1], pct=float(parts[2]),
                   effective_date=parts[3] if len(parts) > 3 and parts[3] else None)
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


def oracle_signals(as_of) -> list[dict]:
    """Expected signals of injected incidents, dated the day each arrived (ground truth: demo/test only)."""
    from app import db
    out = []
    for inc in db.get_incident_ground_truth(as_of):
        for s in inc.get("expected_signals") or []:
            out.append({**s, "created_at": inc["as_of"], "source": f"oracle:{inc['id']}"})
    if out:
        print(f"[oracle] {len(out)} signal(s) from {len({s['source'] for s in out})} injected incident(s) — ground truth, demo only")
    return out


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
    rd, fd = r.riskiest_day or {}, r.first_risky_day or {}
    print(f"\nP(below zero on any of the {7 * r.horizon_weeks} days) = {r.p_shortfall_91d:.1%}   "
          f"threshold {r.risk_threshold:.0%} -> {'ACT' if r.needs_action else 'MONITOR (next check: ' + r.next_check + ')'}")
    print(f"riskiest day = {rd.get('date')} ({rd.get('p_shortfall', 0):.0%})   first risky day = {fd.get('date')}   "
          f"riskiest week = {r.riskiest_week}   first week above {DEFAULT.risk_week_threshold:.0%} = {r.first_risky_week}")
    print_gaps(r)
    print_days(sorted(r.daily, key=lambda d: (-d["p_shortfall"], d["p50"]))[:10], "top 10 riskiest days")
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


def print_gaps(r) -> None:
    if not r.gaps:
        print("\nno cash gaps (no day above the threshold)")
        return
    print(f"\n{'gap':<6} {'dates':<25} {'days':>4} {'risk':>5} {'peak day':<11} {'low p50':>10} {'low 1-in-10':>11} "
          f"{'days<0 p50/p90':>14}")
    for g in r.gaps:
        print(f"{g['id']:<6} {g['start']} → {g['end']:<11} {g['length_days']:>4} {g['p_negative']:>5.0%} {g['peak_day']:<11} "
              f"{money(g['lowest_p50']):>10} {money(g['lowest_p90']):>11} "
              f"{(g['days_below_p50'] or 0):>7.0f}/{(g['days_below_p90'] or 0):<6.0f}")
        print(f"       {g['description']}")
        for c in g["causes"][:5]:
            if c["type"] == "outflow":
                what = f"OUT {c['label']:<22} {money(c['amount']):>9} on {c['date']}" + (" movable" if c["is_movable"] else "")
            else:
                what = (f"IN  {(c['customer'] or '')[:18]:<18} {c['invoice_number']:<9} {money(c['amount']):>9} due {c['due_date']}"
                        f" P(before gap) {c['p_paid_before_gap']:.0%}")
            print(f"         - {what:<78} -{c['contribution'] * 100:.1f} pts, avg shortfall -{money(c['shortfall_reduction'])}")


def print_days(days, title="days") -> None:
    print(f"\n{title}:")
    print(f"  {'date':<11}{'':4}{'p10':>10} {'p50':>10} {'p90':>10} {'P(<0)':>6} {'in':>9} {'out':>9}  events")
    for d in days:
        print(f"  {d['date']:<11}{d['weekday']:<4}{money(d['p10']):>10} {money(d['p50']):>10} {money(d['p90']):>10} "
              f"{d['p_shortfall']:>6.0%} {money(d['expected_inflow']):>9} {money(d['expected_outflow']):>9}  "
              f"{'; '.join(d['events'])[:90]}")


def print_fixes(evals, top: int = 25) -> None:
    print(f"\n{'#':>3} {'':2}{'fix':<70} {'risk after':>10} {'avg gap':>9} {'days<0':>6} {'cost':>8}  approval  touches")
    for e in evals[:top]:
        tag = "★" if e.is_plan else ("=" if e.is_baseline else ("·" if e.free else "$"))
        t = e.touches or {}
        ids = ",".join([f"inv{i}" for i in t.get("invoice_ids", [])] + [f"bill{b}" for b in t.get("bill_ids", [])])
        print(f"{e.rank or '':>3} {tag} {e.label[:70]:<70} {e.p_shortfall_91d_after:>10.1%} {money(e.expected_gap_after):>9} "
              f"{e.expected_days_below_after:>6.1f} {money(e.expected_cost):>8}  {'yes' if e.needs_approval else 'auto':<8}  {ids[:40]}")
        if e.is_plan or e.is_baseline:
            for g in e.gaps:
                print(f"      {g['id']} {g['start']}→{g['end']}: risk {g['before']['p_negative']:.0%} → {g['after']['p_negative']:.0%}, "
                      f"depth below the line p50 {money(g['before']['depth_p50'])} → {money(g['after']['depth_p50'])}, "
                      f"days<0 p50 {g['before']['days_below_p50'] or 0:.0f} → {g['after']['days_below_p50'] or 0:.0f}"
                      + ("  (closed)" if g["closed"] else ""))
        if e.is_plan:
            for s in e.notes:
                print(f"      - {s}")
    if len(evals) > top:
        print(f"  … {len(evals) - top} more rows (use --json for all)")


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
        p.add_argument("--oracle", action="store_true",
                       help="DEMO/TEST ONLY: add the signals a perfect email reader would extract from injected "
                            "incidents (reads ground truth; the agent never does this)")
        p.add_argument("--no-purchases", action="store_true",
                       help="don't estimate future material purchases (bills already received only; optimistic)")

    p = sub.add_parser("run"); common(p)
    p.add_argument("--no-future-sales", action="store_true")
    p.add_argument("--save", action="store_true")
    p.add_argument("--charts", action="store_true")
    p.add_argument("--json", default=None)
    p.add_argument("--buffer", type=float, default=0.0)
    p = sub.add_parser("daily"); common(p)
    p.add_argument("--json", default=None)
    p = sub.add_parser("fixes"); common(p)
    p.add_argument("--target", type=float, default=None)
    p.add_argument("--charts", action="store_true")
    p.add_argument("--json", default=None)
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
    if getattr(a, "oracle", False):
        signals += oracle_signals(getattr(a, "as_of", None) or getattr(a, "end", None))
    cfg = DEFAULT.replace(estimate_purchases=not a.no_purchases)

    if a.cmd == "run":
        r = api.run_forecast(a.as_of, n=a.n, seed=a.seed, include_future_sales=not a.no_future_sales,
                             buffer=a.buffer, save=a.save, extra_signals=signals, config=cfg)
        print_forecast(r)
        if a.save:
            print(f"saved forecast_runs.id = {r.run_id}")
        _dump(r.to_dict(), a.json)
        if a.charts:
            for path in (charts.fan_chart(r), charts.daily_risk_chart(r), charts.shortfall_bars(r),
                         charts.drivers_chart(r)):
                print(f"chart: {path}")
    elif a.cmd == "daily":
        r = api.run_forecast(a.as_of, n=a.n, seed=a.seed, extra_signals=signals, config=cfg)
        print(f"as of {r.as_of}: P(below zero on any day) {r.p_shortfall_91d:.1%}; "
              f"{'ACT' if r.needs_action else 'MONITOR'}; {len(r.gaps)} gap(s)")
        print_days(r.daily, f"all {len(r.daily)} days")
        print_gaps(r)
        _dump(r.to_dict(), a.json)
    elif a.cmd == "fixes":
        inp = build_inputs(a.as_of, extra_signals=signals, config=cfg)
        evals = api.rank_fixes(inputs=inp, n=a.n, seed=a.seed, target=a.target)
        print_fixes(evals)
        _dump([e.to_dict() for e in evals], a.json)
        if a.charts:
            plan = next(e for e in evals if e.is_plan)
            before = api.run_forecast(inputs=inp, n=a.n, seed=a.seed)
            after = api.run_forecast(inputs=inp, n=a.n, seed=a.seed, changes=_levers_from(plan, inp))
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


def _dump(obj, path) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(obj, indent=1, default=str))
        print(f"wrote {path}")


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
