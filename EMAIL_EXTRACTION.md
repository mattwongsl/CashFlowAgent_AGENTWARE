# Email extraction setup

Follow [README.md](README.md) to configure a development database and Adaption,
then run `python -m scripts.run_local_demo` from the activated environment. The
launcher starts Mailpit, the API, the frontend and the **Mailpit-only** worker.
Keep its terminal open. The worker imports and processes incoming Mailpit
messages, runs queued forecasts and captures eligible outbound actions locally.

Processing a new eligible email can enqueue a forecast in the same database
transaction as its terminal extraction outcome, including an email without a
validated signal. Initial seed-backlog emails do not create forecast jobs;
released held-back messages and messages inserted after the seed do. Seed
injections that add bills or invoices enqueue a separate forecast. Each queued
email uses its stable message ID as the analyst event ID. Jobs retry incomplete
investigations with backoff, up to three attempts, and expired claims can be
recovered. The worker polls for work; it does not forecast on every poll.
Check **Agent actions** for forecast activity and failures.

The seed inbox watcher is a separate workflow:
`python -m scripts.watch_seed_emails --since YYYY-MM-DD`. It selects visible
post-seed or released seed messages within the date range, newest insertions
first. Choose `--since` no later than the seeded books date; released story
emails retain their original receipt dates. **Do not run it for the standard
Mailpit-only demo:** it attempts approved plan emails through Gmail by default.
Gmail inbox sync also exists as an optional, separately authorized workflow.

The DeepSeek adapter through Adaption Labs proposes signals; deterministic code checks evidence and
accounting records. The model never gets database access. Emails are sent to
the configured Adaption Labs API when the processing command is run. Usage may incur API charges.

1. Install dependencies in your virtual environment: `pip install -r requirements.txt`.
2. Add `ADAPTION_API_KEY` (or the existing `DRAFT_LLM_API_KEY`) and optionally `EMAIL_EXTRACTION_MODEL` to `.env`. Keep them private.
3. Apply the additive schema migration to **your own** development project with
   `python -m db.apply_schema`. Do not reset or reseed to apply it.
4. Run `python -m unittest discover -s tests -v`.
5. Run `python -m scripts.process_emails --limit 5` for a small initial batch.
   This command writes processing outcomes, calls DeepSeek for filter candidates,
   and may incur costs. Use the existing filter preview first if desired.

The default extraction model is `deepseek-v4-flash`. An optional
`EMAIL_EXTRACTION_BASE_URL` takes priority and uses `ADAPTION_API_KEY` (or the
draft key). Otherwise, if `DRAFT_LLM_ENDPOINT`
is configured, extraction accepts either an HTTPS API base URL or the full
chat-completions endpoint and uses
`DRAFT_LLM_API_KEY` (falling back to `ADAPTION_API_KEY`). Otherwise it uses
`ADAPTION_BASE_URL` and `ADAPTION_API_KEY` (falling back to the draft key).
The model is selected in order from `EMAIL_EXTRACTION_MODEL`,
`DRAFT_LLM_MODEL`, `ADAPTION_MODEL`, then the default. Restart running workers
after changing `.env`. Subject, body, sender, recipient, and receipt time of
emails that pass the filter are sent to the configured provider; validate its
data-handling policies before using real customer data. Existing records may
still contain historical `gemini_*` error codes.

`processed_emails` contains the status, attempts, and raw structured proposal
for review. Validated signals and explicitly `unverified` model observations are written to `payment_signals`.
The cash-risk analyst passes only validated signals into its forecast. Unverified
observations remain available for review and are not proof of payment. New
processing does not route uncertain outcomes to `review_required`; existing
review records remain unchanged and are not automatically reprocessed. Failures are retried on a later command invocation up to three claims.
Workers use ten-minute leases. Avoid running the older filter script with
`--save-exclusions` while extraction workers are running.

Batch output includes `error_categories` counts when failures occur. The latest
sanitized category is also stored in `processed_emails.error_code`. Examples
include `adaption_timeout`, `adaption_rate_limited`, `adaption_not_found`,
`adaption_invalid_response`, `accounting_lookup_error`, and `database_save_error`.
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
No email marks an invoice paid. Promises do not guarantee payment. The watch
worker can queue and run a new forecast after processing relevant messages.

`tests/schema_smoke.sql` is intended only for a disposable local PostgreSQL
database; it runs inside a transaction and rolls back its test data.

## Local Mailpit

The launcher in the README starts Mailpit and the worker together. Open
http://localhost:8025 and use **Control Center** to send a test message. If you
run services separately, use `mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025`
and `python -m scripts.watch_email_forecasts --inbox mailpit --outbox mailpit`.
The worker leaves the seeded inbox backlog alone. DeepSeek usage may incur charges.

For a test message, use `python -m scripts.simulate_incoming_email --as-of
YYYY-MM-DD --invoice NB-12345 --scenario promise`, substituting the current
bank snapshot date and an open invoice number. `delay` and `dispute` are also
available. This generator does not reconstruct historical accounting state.
Mailpit import uses actual receipt time, not simulated message time. The importer
uses Mailpit message IDs for deduplication and sender/recipient addresses for
direction; this heuristic does not authenticate senders.
