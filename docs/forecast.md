# Forecast engine (Monte Carlo, 13 weeks)

The engine answers: *"Given everything Northbound knew at the end of day X, what could the bank
balance do over the next 13 weeks, how likely is it to run out of cash, why, and what fixes it?"*
It is pure Python + NumPy, makes **no LLM or API calls**, and is deterministic for a given `seed`.

```
 db.get_snapshot(as_of) ─┐                                    ┌─► weekly bands, P(shortfall), gap profile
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

There's no history of kept and broken promises yet, so `p_keep` comes from config rather than being
estimated per customer.

## Using it from the agent (for Ashmit)

```python
from forecast import run_forecast, evaluate_changes, rank_fixes, size_facility
from forecast.changes import (MoveBillToDueDate, DeferBill, SendReminder, EarlyPaymentDiscount,
                              Overdraft, InvoiceFinance, CustomChange)

r = run_forecast("2026-11-26")                 # ForecastResult, ~1.5 s
r.p_shortfall, r.riskiest_week, r.gap          # headline risk + depth / days below / first day
r.drivers[:3]                                  # invoices driving the risk (customer, amount, due, expected)
r.spare_cash["weeks_10_13_amount"]             # safe-to-spend
r.summary_text()                               # numbers-only paragraph for the LLM owner note
r.to_dict()                                    # JSON; run_forecast(..., save=True) writes forecast_runs + event_log

ev = evaluate_changes("2026-11-26", [MoveBillToDueDate(bill_id=123), Overdraft(limit=50_000)])
ev.p_shortfall_before, ev.p_shortfall_after, ev.risk_removed, ev.expected_cost, ev.cost_per_pp
ev.gap_reduction        # $ of average shortfall removed: still moves when P(shortfall) is ~100%
ev.needs_approval       # True when it costs money or takes on debt

plan, *others = rank_fixes("2026-11-26")      # plan first (is_plan=True), then free fixes, then paid ones
plan.notes              # the steps; free fixes run automatically, paid ones go to the owner
size_facility("2026-11-26", kind="overdraft")  # smallest limit for P(shortfall) <= 5% + expected interest
```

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

```bash
python -m forecast.cli run --as-of 2026-11-26 --charts --json out/forecast.json   # [--no-future-sales] [--no-purchases] [--save]
python -m forecast.cli fixes --as-of 2026-11-26 --charts
python -m forecast.cli facility --as-of 2026-11-26 --kind overdraft               # or invoice_finance
python -m forecast.cli backtest --start 2026-01-01 --end 2026-08-27
python -m forecast.cli replay --from 2026-11-18 --to 2026-11-29 \
    --signal promise:NB-24215:2027-01-21@2026-11-20 --signal terms:13:75@2026-11-20 \
    --signal remittance:NB-24216:2026-11-26@2026-11-25
```

Charts go to `out/charts/`: fan chart, weekly shortfall bars, drivers, before/after the plan, and
the backtest.

## What it says on seed day (2026-11-26)

![fan](img/fan.png)

| | Default (purchases estimated) | Bills already received only (`--no-purchases`) |
|---|---|---|
| P(shortfall, 13 weeks) | 100% | 100% |
| First week above 50% | week 5 (Dec 25–31) | week 5 |
| Riskiest week | 11 (median low −$141k) | **5** (median low −$62k) |
| Deepest point if short, p50 / p90 | −$155k / −$194k | −$85k / −$116k |
| Recovers within 13 weeks | no | yes, weeks 10–13 (≈ $65k spare by Feb 25) |
| Overdraft needed for ≤ 5% risk | $208k (bank limit is $50k) | $127k |
| Recommended plan | free fixes + 3 discounts + invoice finance + $198k overdraft; ≈ $5.4k | free fixes + 3 discounts + 2 invoice finance + $58k overdraft; ≈ $8.0k |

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
