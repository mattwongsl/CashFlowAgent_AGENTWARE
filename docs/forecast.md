# Forecast engine (Monte Carlo, 91 days)

The engine answers: *"Given everything Northbound knew at the end of day X, what could the bank
balance do on each of the next 91 days, how likely is it to run out of cash, when, why, and what
fixes it?"* It is pure Python + NumPy, makes **no LLM or API calls**, and is deterministic for a
given `seed`.

Results are **daily first**: one row per day, then cash gaps built from risky days, with weeks as a
summary built from the days.

```
 db.get_snapshot(as_of) ─┐                                    ┌─► daily rows, cash gaps + causes, weekly summary
 order book / history ───┼─► inputs.py ─► engine.py ─► 5,000 ─┼─► drivers (which invoices/bills matter)
 accepted email signals ─┘   (+ levers)   (vectorised) futures └─► spare cash, CVaR, owner-note text
                               ▲                                          │
                               └──── changes.py (move bill, overdraft, …) ◄┘  rank_fixes / size_facility
```

## How it works, in plain English

1. **Start** from the bank balance at the end of `as_of`.
2. **Money in.** Every open invoice gets paid on *its due date + a number of days late* drawn from
   that customer's own payment history (only payments made on or before `as_of`).
   - The due date is used exactly once. If an invoice has no due date: issued + terms.
   - An invoice that is already overdue is drawn *conditional on not being paid yet*, so it can't
     be paid "in the past". If the customer has never been this late, an exponential tail takes over.
   - Known future orders (the order book) are invoiced on their planned date and then paid the same
     way.
   - Beyond the order book, each customer keeps ordering at its own historical rhythm and size
     (switchable: `include_future_sales`).
3. **Money out.** Every bill due in the horizon (`snapshot["upcoming_bills"]`: payroll, CRA, rent,
   loan, HST, utilities and received supplier bills), on its scheduled date. Dates never vary.
   - Amounts:
     - **fixed** for contracts (rent, loan, insurance, software);
     - **wobble** for estimates of variable streams (wages, CRA, HST, utilities), with each stream's
       own historical spread;
     - **known** for supplier bills already received.
   - **Future material purchases** for orders not billed yet = order amount × the historical
     purchases-to-sales ratio. They're billed 0–4 weeks before the order ships and paid ~32 days
     later.
   - Small card purchases and bank fees run at their recent daily rate.
   - Owner dividends are the owner's choice and are not forecast.
4. **Shared shock.** Each future gets one economy-wide shift in days that applies to every customer
   at once (mostly small, occasionally a slowdown). Customers aren't treated as fully independent.
5. **Repeat** 5,000 times. Everything is scattered into a `balance[future, day]` grid with one
   `bincount` + `cumsum`. That takes ~30–80 ms, and the full run with all metrics ~1.5 s.

### Common random numbers (why the fix comparisons are exact)

Every invoice, bill, customer order stream and the shared shock has its own random stream, keyed by
`(seed, id)`. Rerunning with a proposed change replays exactly the same 5,000 futures; only what the
change touches differs. So "this fix removes 12 points of risk" is a paired difference, not noise
between two independent runs, and a fix that can't help can never look helpful by luck.

### Customer lateness models (`lateness.py`)

Each customer's "days late" is a probability table over whole days, built in four steps:

| Step | What it does |
|---|---|
| Bootstrap | Each past payment is a small bump (±2 days). This keeps real shapes: Maple Leaf is "usually on time, sometimes ~48 days late". |
| Recency | A payment's weight halves every 180 days. |
| Shrinkage | Thin history is blended with the population: own weight = n/(n+1). |
| Priors without history | Small firms: ~N(3, 6). Large companies: gamma-shaped, mean ~11 days, long tail. Stated terms (Northern Harvest's "75 days") move the due date itself. |

`ForecastResult.lateness` describes every model (n, mean, median, p90, model used).

### Email signals (`inputs.py`)

Only **accepted** rows of `payment_signals` (`validation_status = 'validated'`) created on or before
`as_of`, through `db.get_payment_signals(as_of)`. Demos can add `extra_signals=[…]` or
`--signal` on the CLI. When signals conflict, the most recent one wins.

| Signal | Effect |
|---|---|
| promise / delay / extension with a date | Mixture. With p_keep (0.75, or 0.60 for slow payers) it lands at the date ±1.5 days; otherwise it slips 1+ days, 7 on average (10 for slow payers). |
| promise without a date | Lateness × 0.8 (a nudge toward on time). |
| dispute with an amount | That amount is removed; the rest pays 15 days later. |
| status `disputed`, no signal | The whole invoice pays 15 days later. |
| remittance | Lands on its stated date (day 1 at the earliest), with no chance of non-payment. |
| terms (`{"type":"terms","customer_id","terms_days"}`) | Due date = issued + stated terms for that customer. |
| insolvency (`customer_id`) | That customer's open invoices probably never arrive (85%); its orders are dropped; no new orders. |
| customer_lost (`customer_id`, optional `effective_date`) | No new orders; confirmed orders still ship unless dated after the cut-off. |
| price_change (`category`, `pct`, `effective_date`) | Estimated material purchases billed from that date cost (1 + pct) more. |

There's no history of kept and broken promises yet, so `p_keep` comes from config rather than being
estimated per customer.

## Daily risk and cash gaps (`metrics.daily_table`, `gaps.py`)

This follows Ashmit's flow: daily risk, then a threshold check, then gaps traced to causes, then
fixes compared on identical paths.

1. **Each day.** For day 1–91 (`result.daily`):
   - date and weekday;
   - balance p5/p10/p25/p50/p75/p90/p95;
   - `p_negative` (below zero), `p_shortfall` (below the line: zero, or −limit with an overdraft)
     and `p_below_buffer`;
   - expected money in and out;
   - the known `events` that day ("Payroll $36.8k", "HST $24.6k", "FreshMart NB-24215 due ($33.9k)").
2. **Weekly.** `result.weekly` is built from those rows:
   - money in and out are the sum of the 7 days;
   - the end-of-week bands are the last day's;
   - the busiest day is listed.

   A week's `low_p*` is the lowest balance *within each future*, which is why it can be lower than
   any daily p50.
3. **Threshold.**
   - `p_shortfall_91d` = P(below the line on any of the 91 days).
   - `needs_action = p_shortfall_91d > config.risk_threshold` (default `RISK_THRESHOLD = 0.10`).
   - When it's false, `action = "monitor"`: check again at the next material change or the daily run.
   - Other headline fields: `riskiest_day`, `first_risky_day`, `p_negative_91d`.
4. **Gaps.**
   - Consecutive days with `p_shortfall > threshold` form a gap. Gaps separated by ≤ 2 safe days are
     merged (`gap_merge_days`).
   - Each gap (`result.gaps`) has:
     - `id`, `start`, `end`, `length_days`, `peak_day`, `max_daily_p_negative`;
     - `p_negative`: the chance of going below the line on some day of the gap;
     - depth: `lowest_p50` / `lowest_p90` (the 1-in-10 worse case) and `depth_p50/p90` below the
       line, among futures that go below;
     - duration: `days_below_p50/p90`;
     - `expected_shortfall` ($, all futures);
     - `causes` and a one-line `description`.
5. **Causes.** Two kinds are considered:
   - bills landing in the gap or up to 7 days before it;
   - invoices due by the end of the gap.

   Each is scored on the *same* futures: how much the gap's risk falls if the bill weren't there (or
   moved to its due date), or if the invoice were paid on its due date. When the risk is ~100%, the
   drop in the average shortfall ($) ranks them. Each cause carries its ids (`bill_id` /
   `invoice_id`), amount, date, `is_movable`, `p_paid_before_gap` and the fix type that could help.

**Fixes per gap.** `evaluate_changes` and `rank_fixes` report the 91-day totals *and*, for every
baseline gap, before/after risk, depth and duration (`ev.gaps[k]["before"/"after"]`, `closed`).

`rank_fixes` works like this:
- **Candidates:** first the ones aimed at each gap's causes (move those bills, remind and offer
  discounts on those invoices, finance them), then general candidates.
- **Rows evaluated:**
  - "Do nothing" (the baseline);
  - every single fix;
  - "All free fixes";
  - "All free fixes + each paid option";
  - the greedy plan.
- **Ranking:** remaining 91-day risk (nearest point), then cost, then the average shortfall (gap
  depth), then the expected days below the line (duration). `rank` starts at 1.

Every row has `touches` (`invoice_ids`, `bill_ids`, `levers`), `expected_effect` (one line) and
`needs_approval`, so the execution step can act on it directly.

## Using it from the agent (for Ashmit)

```python
from forecast import run_forecast, evaluate_changes, rank_fixes, size_facility
from forecast.changes import (MoveBillToDueDate, DeferBill, SendReminder, EarlyPaymentDiscount,
                              Overdraft, InvoiceFinance, CustomChange)

r = run_forecast("2026-11-26")                 # ForecastResult, ~2 s
if not r.needs_action:                         # P(below zero on any of 91 days) <= 10%
    ...                                        # r.action == "monitor": wait for the next change / daily run
for g in r.gaps:                               # ordered by date
    g["start"], g["end"], g["p_negative"], g["lowest_p50"], g["days_below_p50"], g["description"]
    for c in g["causes"]:                      # outflows: bill_id, is_movable; inflows: invoice_id, p_paid_before_gap
        ...
r.daily[0]                                     # {"date", "weekday", "p10", "p50", "p90", "p_negative", "events", ...}
r.riskiest_day, r.first_risky_day, r.p_shortfall_91d
r.summary_text()                               # gaps by date with top causes, for the LLM owner note (numbers only)
r.to_dict()                                    # JSON; save=True stores daily + gaps in forecast_runs.details

rows = rank_fixes("2026-11-26")               # ranked: remaining risk, cost, depth, duration
best = rows[0]                                 # rank 1 (usually the plan; find it with e.is_plan)
best.touches       # {"invoice_ids": [...], "bill_ids": [...], "levers": [...]} -> what execution acts on
best.gaps          # per gap: before/after risk, depth, duration, closed
best.expected_effect, best.expected_cost, best.needs_approval
baseline = next(e for e in rows if e.is_baseline)   # "Do nothing"

ev = evaluate_changes("2026-11-26", [MoveBillToDueDate(bill_id=123), Overdraft(limit=50_000)])
ev.p_shortfall_91d_before, ev.p_shortfall_91d_after, ev.gaps, ev.expected_cost, ev.needs_approval
size_facility("2026-11-26", kind="overdraft")  # smallest limit for P(shortfall) <= 5% + expected interest
```

Still available, unchanged: `p_shortfall`, `riskiest_week`, `first_risky_week`, `weekly`, `gap`,
`drivers`, `outflow_drivers`, `spare_cash`, `facility_needed`; on evaluations `p_shortfall_before/after`,
`risk_removed`, `cost_per_pp`, `gap_reduction`, `is_plan`.

**One rename:** the chart data that used to be `result.daily` (a dict of lists) is now
`result.daily_bands`. `daily` is the per-day list.

| Lever | Effect | Cost |
|---|---|---|
| `MoveBillToDueDate(bill_id)` | Pays an early-scheduled movable bill on its due date. | 0 |
| `DeferBill(bill_id, new_date)` | Pays a movable bill after its due date; needs supplier agreement. | 1.5%/month late fee |
| `SendReminder(invoice_id)` | Takes up to 5 days off the slip, never earlier than on time. | 0 |
| `EarlyPaymentDiscount(invoice_id, pct, within_days)` | Accepted with probability 0.5 (0.25 for slow payers). | Expected discount |
| `Overdraft(limit, annual_rate, fee)` | Balance may go to −limit; interest on the drawn amount. | Expected interest + fee |
| `InvoiceFinance(invoice_ids, advance, fee_pct)` | 85% now, the rest minus fees when the customer pays. | 2.5% per started 30 days |
| `CustomChange(when, amount, description)` | Any extra in/out, e.g. buying the die-cutter in week 11. | Given |

Rates and limits default to `db.get_credit_facilities()`.

## Command line

`--oracle` (demo and testing only) adds the signals a perfect email reader would extract from
injected incidents. It reads ground truth, so the agent never uses it (see [incidents.md](incidents.md)).

```bash
python -m forecast.cli run --as-of 2026-11-26 --charts --json out/forecast.json   # [--no-future-sales] [--no-purchases] [--save]
python -m forecast.cli daily --as-of 2026-11-26                                   # all 91 days + gaps
python -m forecast.cli fixes --as-of 2026-11-26 --charts --json out/fixes.json
python -m forecast.cli facility --as-of 2026-11-26 --kind overdraft               # or invoice_finance
python -m forecast.cli backtest --start 2026-01-01 --end 2026-08-27
python -m forecast.cli replay --from 2026-11-18 --to 2026-11-29 \
    --signal promise:NB-24215:2027-01-21@2026-11-20 --signal terms:13:75@2026-11-20 \
    --signal remittance:NB-24216:2026-11-26@2026-11-25
```

`run` prints the gaps table (with causes) and the 10 riskiest days. Charts go to `out/charts/`:
- the fan chart, with each gap shaded and labelled;
- the daily P(negative) chart, with the threshold line;
- weekly bars, drivers, before/after the plan, and the backtest.

## What it says on seed day (2026-11-26)

Seed-story view (`--no-purchases`):

![fan, seed story](img/fan_gaps_known_bills.png)
![daily risk, seed story](img/daily_risk_known_bills.png)

| | Default (purchases estimated) | Bills already received only (`--no-purchases`) |
|---|---|---|
| P(below zero on any of 91 days) | 100% (act) | 100% (act) |
| First risky day / riskiest day | Dec 14 / Feb 8 | Dec 14 / Dec 28 |
| Main gap | **Dec 25 – Feb 25** (63 days, 100%, median low −$155k, below zero ~63 days) | **Dec 25 – Jan 29** (36 days, 100%, median low −$85k, 1-in-10 −$116k, below zero ~28 days) |
| Smaller gaps | Dec 14 (12%) | Dec 14 (12%), Feb 5–6 (17%) |
| Recovers within 91 days | no | yes (≈ $65k spare by Feb 25) |
| Overdraft needed for ≤ 5% risk | $208k (bank limit is $50k) | $127k |
| Rank-1 plan | free fixes + discounts + invoice finance + **$198k overdraft** (above the limit); ≈ $5.6k; 100% → 4.9% | free fixes + discounts + 3 invoice finance + **$39k overdraft** (within the limit); ≈ $10.6k; 100% → 4.9% |

Main-gap causes, seed-story view, in order:
1. Great Lakes linerboard $38.0k (Dec 25, movable);
2. payroll $36.8k (Dec 24);
3. FreshMart NB-24215 $33.9k, due Dec 21: only a 4% chance it arrives before the gap; it usually
   pays ~32 days late;
4. HST $24.6k (Dec 25).

The plan takes that gap from 100% to 5% risk, its median depth from $85k to $8k and its median
duration from 28 to 3 days.

Default view (purchases estimated):

![fan, default](img/fan_gaps.png)
![daily risk, default](img/daily_risk.png)

Top driver in the seed-story view: FreshMart NB-24215 ($33.9k, due Dec 21, usually ~32 days late).
Paid on its due date, it would cut the average shortfall by ≈ $30k.

**Why the two columns differ, and why the default is the honest one.** The seed generates no
supplier bills after seed day, so its deterministic story (`verify_seed`) has no material purchases
after early January. Over the past year Northbound bought ≈ $3.1–3.9k of materials per day. The
engine continues that through the purchases-to-sales ratio, which adds ≈ $220k of payments inside
the horizon.

The backtest confirms this. Without purchases, the forecast was too optimistic by +$135k at week 13
on the tuning dates; with them, the bias was ≈ $0 to +$12k. So with realistic purchasing the gap
doesn't close within 13 weeks. If the demo should keep the "recovers by week 10" story, the seed
needs future supplier bills (or a fuller order book): that's a story decision, not an engine one.
`--no-purchases` shows the seed's view.

## Calibration (walk-forward backtest)

`backtest(start, end)` reruns the forecast from each weekly `as_of` between 2026-01-01 and
2026-08-27 (35 dates), using only what was known that day, with future sales simulated like the live
forecast. It compares against the real daily balance, with the one owner dividend added back.

![backtest](img/backtest.png)

| Period | 80% band holds | 90% band holds | Typical error of the median (wk 1 → wk 13) | Low-balance score (base rate) | Invoice dates inside the 80% interval |
|---|---|---|---|---|---|
| Tuning half (Jan–Apr, 17 dates) | 89% | 95% | $19k → $18k | 0.055 (0.062) | 82% |
| **Test half (May–Aug, 18 dates)** | **75%** | **88%** | **$14k → $46k** | **0.101 (0.250)** | **92%** |

The low-balance score is the Brier score for "lowest balance in week k below $X" (X = $35k, $75k,
$115k: the 10th, 25th and 50th percentiles of actual weekly lows, since the history never went below
zero). Lower is better; the base rate
is what you'd get by always predicting the historical frequency.

**Tuned on the first half only** (`config.py`, marked `[tuned]`):
- `shrinkage_k` 5 → 1;
- `kde_bandwidth` 3 → 2;
- `shock_sd_days` 3 → 1;
- `slowdown_prob` 0.10 → 0.05;
- purchase-ratio window 180 → 90 days;
- purchase noise 10% → 5%.

The first-half 80% coverage went from 0.92 to 0.90, 90% coverage from 0.99 to 0.95, and week-13
bias from +$33k to +$11k.

Structural fixes found by the same diagnostics, comparing forecast and actual money in and out:
- the order book for past dates had included later drafts, a leak that also blocked new orders;
- some purchases were counted twice;
- materials are now billed with a spread lead time.

**Honest read.**
- On unseen dates the bands are slightly too narrow (75% instead of 80%; 88% instead of 90%).
- The median is too pessimistic by up to $25k at week 13. In summer the seeded sales outran the
  90-day purchase ratio.
- Shortfall probabilities are well ranked (score 0.10 against 0.25 for the base rate) but run a
  little high: when it predicts ~12%, it happened ~3% of the time.
- Error grows with distance, as it should: $14k in week 1, $46k in week 13.

## Assumptions and limitations

- **Owner draws and shareholder loans** aren't forecast (the backtest adds the one dividend back).
  Supplier timing is a decision (levers), not randomness.
- **History is thin:** 9–21 paid invoices per customer, and a year of synthetic data. Customers
  order on fairly regular cycles in the seed (gap CV ~0.15–0.3), which the order model learns.
- **Overdraft interest** isn't fed back into the balance (small next to the gap). The overdraft is
  modelled as a threshold, not a separate account.
- **Purchases** follow sales (ratio + lead time). The seed's purchases are actually time-based, so
  purchase timing is the largest source of week 5–13 error.
- **Bank data after seed day:** a forecast dated later uses the last known balance (`balance_date`
  says so), and nothing gets paid between those days.
- **p_keep for promises, discount acceptance and reminder effect** are priors in config. There's no
  outcome history yet to estimate them.

## How to explain this to judges

We simulate 5,000 possible futures of the bank account. Each unpaid invoice is paid on a date drawn
from that specific customer's real payment behaviour, so FreshMart is ~32 days late and Maple Leaf
is erratic. There's a shared slowdown factor so customers aren't assumed independent. The model only
ever sees data up to the forecast date, and a walk-forward backtest on unseen months shows the bands
hold most of the time and the risk estimates rank well. Every proposed fix is replayed on the exact
same 5,000 futures (common random numbers), so "this removes 12 points of risk for $800" is a fair,
noise-free comparison.
