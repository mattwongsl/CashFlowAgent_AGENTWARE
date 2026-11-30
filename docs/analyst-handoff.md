# Cash-risk analyst handoff

The analyst accepts any dated ledger snapshot from your dev database. It runs the
91-day forecast, investigates if the risk exceeds the owner's limit, and publishes
a report and any recommended actions. The same runner handles a new bill, an
invoice change, a bank transaction, a classified email, or the daily check.

## Upgrade your existing forecasting setup

Keep your current clone, virtual environment, `.env`, and personal Supabase
project. Your local ledger and your teammate's staged issues are stored in
separate databases.

1. Fetch `origin/ash/cash-risk-analyst` and bring it into your development branch.
   If you are merging it into work in progress, save your current changes first.
   The commands below assume you are already on your own development branch.

   ```bash
   git fetch origin
   git merge origin/ash/cash-risk-analyst
   ```

2. Activate your existing Python environment and refresh its requirements
   from the repository root.

   ```bash
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

3. Add any missing analyst settings to your existing local `.env`. Use your
   own provider credentials or team credentials shared privately.

   | Setting | When you need it |
   |---|---|
   | `ADAPTION_API_KEY` | When an above-threshold forecast needs a model investigation |
   | `CASH_RISK_MODEL` | Optional override for `deepseek-v4-flash` |
   | `ADAPTION_API_KEY` | Also used by the email pipeline to classify new messages |
   | `DASHBOARD_API_TOKEN` | When opening the local dashboard. Use a separate random token. |

   Keep your current `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, and
   `SUPABASE_DB_URL`. Confirm they point to your personal dev project. Match the
   REST project's reference to the direct database host or the session pooler's
   `postgres.<project-ref>` username. Keep real values in `.env`; the example
   file contains empty credential fields.

4. Apply the schema to your existing ledger. This adds the plan and approval
   tables, installment tracking, and publication and execution functions.
   The migration preserves your existing ledger and demo issues.

   ```bash
   python -m db.apply_schema
   ```

## Run your own issue

Add or change a dated record in your own ledger. For a bank event, refresh
the dated `bank_balance` and link any matched invoice or bill. For a quick test
on an existing Northbound seed, preview
`python -m scripts.inject_incidents --scenario demo3 --dry-run` and remove
`--dry-run` once to insert the issues. Each injector run adds records. The
`demo3` repair and tax bills let you exercise a cash shock before setting up any
new email processing. See [available incident types](incidents.md).

Use the date when the event became known and a stable ID for that event. For
an injected scenario, take the business date from the latest dated bank
balance as shown below. For a manual change, set the date to match your event.

```bash
BUSINESS_DATE="$(python -c 'from app import db; print(db.get_current_balance()["date"])')"
mkdir -p out
python -m app.cash_risk_analyst \
  --as-of "$BUSINESS_DATE" --trigger bill --event-id "repair-$BUSINESS_DATE" \
  --risk-limit 0.10 > out/repair-analyst.json
```

Set `--dry-run` to preview the report. A dry run can call Adaption above the
risk threshold. Set `CASH_RISK_MODEL` to override the default,
`deepseek-v4-flash`. Use approved data with Adaption. The model receives the
ledger and evidence relevant to a flagged investigation. At or below the
limit the analyst saves a forecast with `status: monitor` and uses zero model
tokens. Use an above-threshold snapshot to exercise the rest of the workflow.

For an email issue, use your existing inbox pipeline or the [local Mailpit
worker](../EMAIL_EXTRACTION.md#local-mailpit). Let the classifier process the
message, then run the same command with `--trigger email` and the imported
`message_id` as the event ID. Use the Toronto business date of receipt when
testing Mailpit. The analyst reads validated signals and unresolved review
candidates for that date while keeping seed scoring data out of the workflow.

Historical runs rely on the dated records available in the database. Use a
fresh snapshot for operational decisions when invoice disputes, facility
terms, or other mutable ledger details have changed since the date being replayed.

The Python entry point for a scheduler or webhook consumer is
`app.cash_risk_analyst.run_configured_case(as_of, trigger, event_id=..., risk_limit=...)`.
Triggers are `daily`, `invoice_change`, `bill`, `bank_txn`, `email`, and `manual`.
Call it after the corresponding data commit or classification. Use the same
ID for retries of one event. Repeating a completed run with the same dated inputs
returns its existing IDs. An incomplete investigation can be retried. A
changed snapshot has a new case key, so the executor should recheck older
proposals before taking action.

The model gets up to 40 tool calls by default. A small bundle can run missing
free comparisons inside a single tool call. It can compare up to four selected
plans through `test_plans`, with the free plans first. Decide on dependent
comparisons after seeing the earlier results. The model gets more detail on
recent comparisons and keeps older plans in context by their risk, cost,
remaining gaps, and conditional outcomes. The saved report retains the detailed
trace.

If Adaption returns HTTP 429, the report records any retry delay it supplied.
The simulator can still hand over a plan that has enough evidence and meets
the risk limit. When the case remains incomplete, retry the same event after
the provider quota recovers. The request counter and the inference quota can
behave independently.

If the model reaches its tool-call cap without a recommendation,
`investigation_progress` shows how many plans were tested and how many evidence
checks completed. Retry the same event with `--max-tool-calls 50` if the case
needs more exploration.

## See the result

Open the saved JSON report and read `baseline.risk_91d`, `recommendation`,
and `action_ids`. The analyst also saves the report to your dev database
unless you passed `--dry-run`. For the dashboard, keep using your existing
local setup or start the API and frontend in two terminals:

```bash
# From the repo root, with the Python environment active
uvicorn dashboard_api.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

```bash
cd frontend
npm ci
npm run dev
```

Open the URL printed by Vite, enter your `DASHBOARD_API_TOKEN`, and select the
business date from the analyst run. **Overview** shows the saved forecast.
**Agent actions** shows the case, evidence, drafts, and current approval.

## What to consume

- `forecast_run_id` links the 91 daily rows and 13 weekly summaries in
  `forecast_runs`. `event_log` at step `cash_risk_analyst` holds the full case:
  baseline, tool arguments/results, usage, rationale, and selected simulation.
- `recommendation.plan_id` identifies a bundle. If `action_ids` is nonempty,
  call `app.db.get_action_plan(plan_id)` for the exact `terms`, current
  decision, and individual `actions`. The report is the original recommendation.
  Use the current plan records for execution state.
- Each action identifies its type and record, proposed dates or amounts, and
  any counterparty checks. Email actions carry `actions.draft_text` and
  `actions.details.email_subject` as well as target IDs for looking up the
  intended recipient. Use `actions.id` as a durable execution reference.
- A free bundle starts `approved`. If an action incurs cost or debt, the
  entire bundle starts `awaiting_approval`. Show the stored terms to the
  authenticated client. After they decide, call
  `app.db.decide_action_plan(plan_id, decision, client_actor, plan["terms"])`.
  An approval is permission to act within those terms. Recheck the ledger,
  recipients, and terms before dispatch. Treat a new fee or changed terms as a
  new proposal for review.
- An `unresolved` recommendation has an empty execution queue and gives
  the residual risk, amount of additional liquidity, and next risky date
  when one is available. Review its scenarios and longer-term drivers with
  the owner. `investigation_status` with no recommendation means the model
  stalled or failed, so use the trace and retry or review manually.

Read the plan from your execution code after checking for action IDs.

```python
import json
from pathlib import Path

from app import db

report = json.loads(Path("out/repair-analyst.json").read_text())
if report.get("action_ids"):
    plan = db.get_action_plan(report["recommendation"]["plan_id"])
    # Inspect plan["terms"], plan["actions"], and plan["action_plan_decisions"].
```

The local dashboard token grants read access. Record client approvals through
the authenticated application your executor uses.

## Dispatch the action

| Action type | Executor step |
|---|---|
| `reschedule_bill` to the contractual due date | Call `app.db.apply_bill_due_date_move(action_id)`. The database checks the original and new dates, applicability, and bundle approval, then records completion atomically. |
| `reminder` | Resolve and validate the customer's recipient. Use the recorded invoice and requested date in the email draft. Record delivery and follow up against bank receipts. |
| `discount_offer` | Obtain client approval of the amount and deadline before dispatch. Track acceptance and payments independently. |
| `reschedule_bill` beyond the due date | Check the supplier's acceptance and fee before changing the ledger. The due-date move helper rejects this action. |
| `split_supplier_payment` | Agree to the exact dated amounts and fee. After supplier confirmation and any client approval, use `app.db.confirm_bill_payment_schedule` with the plan ID. Use `app.db.allocate_bill_payment` as matched bank transactions arrive. |
| `overdraft`, `invoice_finance` | Obtain client approval, then confirm available funds, rates, fixed fees, and dates with the lender. Only record a draw or advance when it is arranged. |

### Follow-up and schedule changes

Apply the updated schema once with `python -m db.apply_schema`. This migration
uses the existing action and payment schedule tables. In **Agent actions**,
approve the exact bundle and choose **Preview schedule change**. The preview uses
the current ledger and shows the risk with that change applied. For supplier
extensions and splits, copy the request draft and record the supplier's written
confirmation to the exact amounts, dates and fee before applying. Extensions use
zero additional fee. For a counteroffer, test and approve the revised terms first.

Run `python -m scripts.watch_email_forecasts --inbox gmail --daily` after
`python -m scripts.connect_gmail --inbox`. **Payment follow-up** shows the latest
validated reply and the remaining bank-verified balance for each sent reminder or
offer. A missed due or promised date, a relevant reply, or a posted cash receipt
can queue a new forecast. Mailpit works for inbox testing with `--inbox mailpit`.

Upload a reconciled CSV under **Payment follow-up**, or use the CLI below.
Import CAD statement transactions with positive receipts and negative debits.
Keep `external_id` stable across exports, and use the same `--source` each time.
The closing balance must equal the last recorded balance plus the new rows.
Supply a verified `invoice_number` when possible. If it is omitted, a single
known Northbound invoice number in the description can link the receipt. Other
transactions update cash without a match. Example for a bank account with a
previous balance of CAD 1,000.00.

```csv
external_id,booked_on,amount,description,invoice_number
bank-001,2026-11-30,40.00,Partial payment for NB-24051,NB-24051
```

```bash
python -m scripts.import_bank_statement statement.csv --source operating-cad --as-of 2026-11-30 --closing-balance 1040.00
```

The bank connector takes booked statement rows. A live banking or Xero feed
can submit them through the same import function once connected.

Customer and supplier what-if results are conditional. Plans are compared on
common random draws over all 91 days. The default risk result leaves unconfirmed
customer behavior and supplier terms at their baseline. The overdraft cost
models draw interest under the recorded annual rate. Confirm facility and
standby fees with the lender. Generic cash-flow ideas are reviewable
simulations outside the executor queue.

Outbound delivery, its durable send claim, automatic trigger scheduling,
client identity on the approval screen, and lender calls are executor
integration points. External industry research is unwired. The analyst
still returns internal evidence on concentration, payment history, and recurring
commitments when the gap remains open.

## Run offline tests without credentials

```bash
mkdir -p out
PYTHONPATH=tests .venv/bin/python -m test_analyst_scenarios > out/analyst-scenarios.json
```

These tests run the real simulator with scripted model responses and synthetic
ledger fixtures. The free case moves two supplier payments, the mixed case adds
an overdraft that requires approval, and the hard case evaluates a supplier
split and a funding bundle before handing off an unresolved gap. Each case
records the model-facing evidence and simulated outcomes. The
[live DeepSeek setup](../README.md#quick-start) uses an Adaption API key and a Supabase sandbox.
