# Email extraction setup

Validated payment signals now enqueue a forecast in the same database
transaction as extraction. Apply the updated schema to a development database,
then run `python -m scripts.watch_email_forecasts` while monitoring is desired.
Each queued email uses its stable message ID as the analyst event ID; the
worker retries incomplete investigations and recovers expired claims. The
Mailpit watcher also runs one queued forecast per poll. No forecast is queued
for irrelevant or exclusively unverified signals. Forecasting uses the Toronto
date when the signal was processed, so late-arriving mail includes the signal.
This does not implement Gmail inbox sync or automatic email/calendar actions.

For the seeded database inbox, run
`python -m scripts.watch_seed_emails --since YYYY-MM-DD`. The date is the
earliest Toronto receipt date to process; choose it deliberately to avoid
processing the historical seed backlog. Held-back emails released by
`scripts/drip_email.py` retain their original receipt date, so set `--since`
early enough to include them. Leave the watcher running. It polls visible seed
emails, runs extraction, and processes one queued forecast each cycle.
Within the eligible date range, the seed watcher processes the newest
unprocessed messages first, up to `--limit` per poll. A sustained stream of
new messages can delay older backlog items. The date filter still applies;
held-back messages retain their original receipt dates.

The Gemini adapter proposes signals; deterministic code checks evidence and
accounting records. The model never gets database access. Emails are sent to
Google's API when the processing command is run. Usage may incur API charges.

1. Install dependencies in your virtual environment: `pip install -r requirements.txt`.
2. Add `GEMINI_API_KEY` and optionally `GEMINI_MODEL` to `.env`. Keep them private.
3. Apply the additive schema migration to **your own** development project with
   `python -m db.apply_schema`. Do not reset or reseed to apply it.
4. Run `python -m unittest discover -s tests -v`.
5. Run `python -m scripts.process_emails --limit 5` for a small initial batch.
   This command writes processing outcomes, calls Gemini for filter candidates,
   and may incur costs. Use the existing filter preview first if desired.

`processed_emails` contains the status, attempts, and raw structured proposal
for review. Validated signals and explicitly `unverified` model observations are written to `payment_signals`.
New processing does not route uncertain outcomes to `review_required`; existing review records
remain unchanged and are not automatically reprocessed. The forecast reads unverified signals too.
An observation without a matched invoice, or with an unsupported type, is ignored by the current forecast.
A linked but unverified signal can change forecast results; it is not proof of payment. Failures are retried on a later command invocation up to three claims.
Workers use ten-minute leases. Avoid running the older filter script with
`--save-exclusions` while extraction workers are running.

Batch output includes `error_categories` counts when failures occur. The latest
sanitized category is also stored in `processed_emails.error_code`. Examples
include `gemini_timeout`, `gemini_rate_limited`, `gemini_not_found`,
`gemini_invalid_response`, `accounting_lookup_error`, and `database_save_error`.
Error messages and email content are not copied into error codes. Existing
generic `processing_error` records cannot be diagnosed retroactively. A retry
clears the old category when claimed. `failure_recording_errors` means saving
the failure itself failed; the lease must expire before another attempt.

The validator marks uncertain cases unverified; original model proposals are retained in `processed_emails.extraction_result`. It accepts
explicit ISO dates and simple expressions such as today, tomorrow, and in 3 days,
resolved from the received timestamp in Toronto. Ambiguous relative dates and
unknown customer addresses yield unverified observations. Delay and extension signals with a
supported date may be saved; payment claims with unsupported amount fields
are stored as unverified observations; remittance amounts remain in the raw extraction because the signal table has no general amount column. A sender-address match does not authenticate the sender.
No email marks an invoice paid. Promises do not guarantee payment. Forecast
notification, review UI, and automatic forecast reruns are not implemented.

`tests/schema_smoke.sql` is intended only for a disposable local PostgreSQL
database; it runs inside a transaction and rolls back its test data.

## Local Mailpit

Start `mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025` and open
http://localhost:8025. Start `python -m scripts.watch_mailpit` in another
terminal; it polls and processes Mailpit messages while running, without
processing the seeded backlog. Gemini usage may incur charges.

For a test message, use `python -m scripts.simulate_incoming_email --as-of
YYYY-MM-DD --invoice NB-12345 --scenario promise`, substituting the current
bank snapshot date and an open invoice number. `delay` and `dispute` are also
available. This generator does not reconstruct historical accounting state.
Mailpit import uses actual receipt time, not simulated message time. Outbound
reminder delivery and forecast notification are not implemented. The importer
uses Mailpit message IDs for deduplication and sender/recipient addresses for
direction; this heuristic does not authenticate senders.
