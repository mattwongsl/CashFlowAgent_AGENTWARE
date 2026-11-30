# Forecast reminders and Gmail

## Approved analyst plans

New analyst bundles require an owner decision on the dashboard. After approval,
run `python -m scripts.watch_email_forecasts` (or the seed watcher). It executes
approved invoice reminders and discount offers using the exact recorded plan
terms. It checks current invoice and recipient, validates the Gmail sender,
and atomically claims the action and stores the outbound intent before Gmail
submission. Text is drafted after approval. The Outbound emails page shows the
intent and result. Other action types are not dispatched by this worker.

An error after a claim leaves the action in `sending` and the email as
`submission_pending`; inspect Gmail Sent and the database and reconcile
manually. Do not reset the action to approved without establishing whether it
was sent. Gmail acceptance does not prove delivery. The database schema must
be applied to a development project before starting the worker. Provider
credentials and a configured `BUSINESS_EMAIL` are required. The dashboard is
a local shared-token tool and does not provide individual user identities.

This prototype connects the current forecast engine's `SendReminder` levers to
reviewable action records and Gmail sending from the dashboard. After Gmail
accepts a message it submits a copy to local Mailpit. It does not change the
database schema or apply migrations. This is a local, single-user prototype, not
a production mail delivery system.

## Mailpit-only demo

Mailpit can handle both sides of an approved analyst plan locally. Start it on loopback,
then start the worker in a second terminal.

```bash
mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025
.venv/bin/python -m scripts.watch_email_forecasts --inbox mailpit --daily
```

The worker uses Mailpit as its outbox when `--inbox mailpit` is set. Approve the plan in
Agent actions and open [Mailpit](http://localhost:8025) or **Outbound emails** to see the
capture. Local captures are labeled separately from Gmail submissions.

On a demo ledger with `demo_auto_reminders` enabled in `agent_control`, eligible tested reminders
from a Mailpit investigation go directly to the worker. Control Center shows their receipts under
**Action outcomes**. The owner still reviews any overdraft or discount offer. The forecast waits
for new payment evidence before crediting an improvement from customer outreach.

Open **Control Center** at `http://localhost:5173/workflow`. Select an open
invoice and choose a promise, delay or dispute. The timeline follows that
message from receipt through classification, forecast and analyst outcome.
Review and approve that message’s plan directly below its timeline. The action
outcomes show the recorded Mailpit capture or ledger schedule change. Plans
that still need lender confirmation show that status separately.

## Connect Gmail (OPTIONAL)

1. Enable the Gmail API in a Google Cloud project. Configure the OAuth consent
   screen and, while in testing, add the intended sender as a test user.
2. Create a **Desktop app** OAuth client and save its downloaded JSON as
   `credentials.json` in the project root. This and `token.json` are ignored
   by Git. Treat both files as credentials and never commit them.
3. In the project root, install dependencies and set `BUSINESS_EMAIL` to the
   exact Gmail account that will send mail. Configure the Supabase values and
   a long random `DASHBOARD_API_TOKEN` as described in README.
4. Run `.venv/bin/python -m scripts.connect_gmail` and open the printed URL in
   a browser **on the same machine**. The callback listens on 127.0.0.1:8765;
   a browser on a different machine cannot reach it. Sign in as BUSINESS_EMAIL
   and grant Gmail send and email identity access. The refresh token is saved
   in `token.json` with owner-only permissions. Existing tokens are not
   overwritten; revoke or move an old token before reconnecting. Optional
   `GMAIL_OAUTH_CLIENT_FILE` and `GMAIL_TOKEN_PATH` select other secure paths.
   For inbound replies, run `.venv/bin/python -m scripts.connect_gmail --inbox`
   when authorizing and grant the additional Gmail read permission.

The environment must be able to reach Google OAuth, identity, and Gmail API
endpoints. A restricted network needs `accounts.google.com`,
`oauth2.googleapis.com`, `www.googleapis.com`, and `gmail.googleapis.com`.
Credential and token files are local secrets; do not place them in environment
setup scripts, shared checkouts, or client-side code. The token can expire or
be revoked; reconnect if required.

With a configured, seeded development Supabase project, install dependencies
and create actions from one saved forecast and its recommended plan:

```python
from datetime import date
from forecast import run_forecast, rank_fixes
from app.outbound_email import stage_reminders

today = date.today()
forecast = run_forecast(as_of=today, save=True)
plan = rank_fixes(as_of=today)[0]
action_ids = stage_reminders(plan, forecast.run_id)
print(action_ids)
```

Use the same date and model settings for both calls. `stage_reminders` supports
only reminder levers; discount offers and all other changes are ignored. It
validates that each invoice is currently open and not disputed. It records each
draft in `actions` with the saved `forecast_run_id`, invoice ID and
`awaiting_approval` status. Calling it again creates additional actions: review
existing actions before staging again. Staging multiple reminders is not a
transaction; if one fails, earlier drafts may already have been created.

Start Mailpit on loopback as described in EMAIL_EXTRACTION.md and start the
dashboard. On **Email drafts**, choose Review and check the sender, recipient,
subject and body. **Send with Gmail** sends a real email; it also tries to
capture a copy locally after Gmail accepts it. Gmail must be connected first.
The dashboard remains a shared-token local development tool; do not expose it
publicly. Gmail API acceptance is not proof that the recipient received or
paid the invoice.

Gmail submissions create `outbound_gmail` email records. The action remains
`sending` and the record remains `submission_pending` when Gmail's result is
uncertain; inspect Gmail Sent and the record before any further action. Once
Gmail's response and database updates succeed, the action is `sent` and the
record carries the Gmail message ID in its labels. A Mailpit error is reported
separately and does not undo or resend the Gmail message.

For a Mailpit-only test without sending to Gmail, review the exact recipient
and message and copy the returned digest into the second command:

```bash
python -m scripts.outbound_reminders ACTION_ID
python -m scripts.outbound_reminders ACTION_ID --send-reviewed REVIEW_DIGEST
```

The digest binds the reviewed content and recipient to the submission; changed
invoice data or draft content requires a fresh action. Submission atomically
claims the action, records an outbound intent in `emails`, then submits via
SMTP on `127.0.0.1:1025`. The row has `source=outbound_mailpit`,
`visible=false`, and `thread_id=action:<id>` so the inbound agent does not
process its own message and the action can be traced. `received_at` is the
attempt time, not a customer receipt time. A successful local capture sets the
email label and action status to `captured_mailpit`. It proves neither delivery
nor payment. Sending is never triggered by running a forecast alone.

If submission or a database update fails after claiming, the action stays in
`sending` or may have a pending email record. The result can be ambiguous:
inspect the local Mailpit message and database before deciding what happened.
There is deliberately no automatic retry. The current reset truncates actions
but does not remove `outbound_mailpit` or `outbound_gmail` emails; their action references can
become stale, especially if action IDs are reused. Use a disposable development
database and account for this before resetting.

For production delivery, agree on a durable outbound schema and migration with the
team: bind each approved message's recipient, content and provider ID to its
action, track attempts and uncertain outcomes, enforce idempotency across
actions, and preserve an audit trail. Add production authorization and a reconciliation process for ambiguous
provider responses. The present table/label convention is a prototype, not a
reliable production delivery ledger. A new table is not required to capture
this local prototype, but a dedicated outbox/attempt table is recommended for
real sending. Do not automatically interpret an email or a payment promise as
money received; feed validated responses and actual payments back into the
forecast separately.
