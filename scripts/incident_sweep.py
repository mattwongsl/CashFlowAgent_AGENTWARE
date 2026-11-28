"""Inject many random incident mixes and measure how the forecast + fix ranking respond.

    python -m scripts.incident_sweep --runs 20 --per-run 3 [--n 2000] [--json out/incident_sweep.json]

For each seed: clear incidents, inject a random mix, run the forecast WITH the oracle signals
(i.e. assuming the email pipeline reads every email perfectly), then check whether the business can
get back under the risk target WITHOUT borrowing (every non-borrowing fix the forecast models, applied
together: move early bills, reminders, early-payment discounts), and if not, how much overdraft it
would need. It measures the business, not the agent: choosing and wording fixes is the agent's job. This measures the forecast/fix side on the forecast's OWN estimates: it is not an
outcome test (nothing is played forward in time). Leaves the database with no incidents.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from app import db
from db.connection import get_connection
from db.reset import remove_incidents
from forecast import api
from forecast.config import DEFAULT
from forecast import changes as C
from forecast.engine import simulate
from forecast.inputs import build_inputs
from seed import incidents as I


def oracle(as_of) -> list[dict]:
    return [{**s, "created_at": inc["as_of"]} for inc in db.get_incident_ground_truth(as_of)
            for s in inc.get("expected_signals") or []]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--per-run", type=int, default=3)
    ap.add_argument("--first-seed", type=int, default=1)
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--json", default="out/incident_sweep.json")
    a = ap.parse_args()
    with get_connection() as conn:
        remove_incidents(conn)
    today = db.get_current_balance()["date"]
    base = api.run_forecast(today, n=a.n)
    limit = next((f["limit_amount"] for f in db.get_credit_facilities() if f["type"] == "overdraft"), 0) or 0
    print(f"baseline {today}: P(short)={base.p_shortfall_91d:.1%} ({base.action})   bank overdraft limit ${limit:,.0f}\n")
    print(f"{'seed':>4}  {'incidents':<44} {'risk':>6} {'no-bank fixes':>13} {'overdraft needed':>16}  verdict")
    rows = []
    try:
        for seed in range(a.first_seed, a.first_seed + a.runs):
            incs = I.inject_random(a.per_run, seed)
            inp = build_inputs(today, extra_signals=oracle(today))
            r = api.run_forecast(inputs=inp, n=a.n)
            target = inp.config.shortfall_target
            no_bank, need = None, 0.0
            if r.needs_action:
                sim = simulate(inp, a.n, 42)
                free, paid = api.candidate_fixes(inp, sim)
                levers = free + [lv for lv in paid if not C.borrows(lv)]
                ev = api.evaluate_changes(changes=levers, inputs=inp, n=a.n, seed=42)
                no_bank = ev.p_shortfall_after
                if no_bank > target:
                    after = simulate(C.apply_all(inp, levers), a.n, 42)
                    need = api._size_overdraft(after, target)
            if not r.needs_action:
                verdict = "absorbed (monitor)"
            elif no_bank <= target:
                verdict = "fixable without the bank"
            elif need <= limit:
                verdict = "needs the overdraft (within limit)"
            else:
                verdict = "needs a bank conversation"
            row = {"seed": seed, "kinds": [i.kind for i in incs], "titles": [i.title for i in incs],
                   "p_shortfall_91d": r.p_shortfall_91d, "needs_action": r.needs_action, "n_gaps": len(r.gaps),
                   "risk_after_no_bank_fixes": no_bank, "overdraft_needed": round(need, 2), "verdict": verdict,
                   "back_to_monitor_without_bank": (not r.needs_action) or no_bank <= inp.config.risk_threshold}
            rows.append(row)
            print(f"{seed:>4}  {', '.join(row['kinds'])[:44]:<44} {r.p_shortfall_91d:>6.1%} "
                  f"{(f'{no_bank:.1%}' if no_bank is not None else '—'):>13} {need:>16,.0f}  {verdict}", flush=True)
            with get_connection() as conn:
                remove_incidents(conn)
    finally:
        with get_connection() as conn:
            remove_incidents(conn)
    v = Counter(r["verdict"] for r in rows)
    print(f"\n{len(rows)} runs: " + ", ".join(f"{k} {c}" for k, c in v.most_common()))
    calm = sum(1 for r in rows if r["back_to_monitor_without_bank"])
    print(f"without borrowing, {calm}/{len(rows)} end below the {DEFAULT.risk_threshold:.0%} action threshold (monitor); "
          f"{sum(1 for r in rows if r['verdict'] in ('absorbed (monitor)', 'fixable without the bank'))}/{len(rows)} "
          f"meet the {DEFAULT.shortfall_target:.0%} target")
    print("(forecast estimates assuming perfect email reading; not a played-forward outcome)")
    Path(a.json).parent.mkdir(parents=True, exist_ok=True)
    Path(a.json).write_text(json.dumps({"baseline": base.p_shortfall_91d, "overdraft_limit": limit, "runs": rows}, indent=1, default=str))
    print(f"wrote {a.json}")


if __name__ == "__main__":
    main()
