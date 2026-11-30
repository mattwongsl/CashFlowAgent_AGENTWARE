# Outbound email

The standard demo uses **Mailpit only**. Mailpit captures messages on your computer; it does not deliver them to customers. Follow [README.md](README.md) to configure a disposable development database, opt in to demo reminders and start the local services. The launcher runs Mailpit, the API, the frontend and the Mailpit-only worker in one terminal.

## Mailpit demo and analyst plans

1. Run `python -m scripts.run_local_demo` from the project root with `.venv` active. Keep it running.
2. Open [Control Center](http://127.0.0.1:5173/workflow), select an open invoice and submit a test email.
3. Watch the investigation and review any proposed terms. With `demo_auto_reminders` enabled as shown in the README, eligible tested, zero-cost invoice reminders from a Mailpit investigation can be captured automatically. Discount offers, overdraft and other applicable terms require owner review.
4. Check **Action outcomes**, **Outbound emails** and [Mailpit](http://127.0.0.1:8025). A capture records outreach, not customer payment or actual delivery. Forecasts do not assume a customer has paid merely because a reminder was captured.

The worker executes supported approved invoice reminders and discount offers using the recorded terms. It validates the plan, invoice, recipient and deadline, claims the action and records the outbound intent before submitting to Mailpit. It does not dispatch every proposed action type. Bundle email text uses fixed templates; the separate [DeepSeek reminder draft generator](docs/outbound-draft-generation.md) is not connected to the automatic bundle executor.

For a manual start instead of the launcher, keep these processes running in separate terminals alongside the API and frontend:

```bash
mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025
.venv/bin/python -m scripts.watch_email_forecasts --inbox mailpit --outbox mailpit --interval 5
```

`--daily` is optional and also queues a daily forecast. Do not run the seed watcher for the Mailpit-only demo: it uses a different outbound transport. Don't start a second worker for the same demo unless you understand the shared queues and transport selection.

If a submission or database update fails after the claim, the action can remain `sending` with a `submission_pending` record. Inspect the Mailpit capture and database before taking further action; automatic retries could duplicate an accepted submission. A successful local capture is marked `captured_mailpit`.

## Optional: Gmail outbound integration

Gmail is **not required** for setup or the Mailpit demo. This separate path sends real emails. The seed customer addresses are fictional: use a controlled development recipient and verify the actual address before approving a real send. Gmail acceptance does not establish delivery or payment.

1. In Google Cloud, enable the Gmail API and configure the OAuth consent screen. While the app is in testing, add the sender account as a test user.
2. Create a **Desktop app** OAuth client and save the downloaded JSON as `credentials.json` in the project root. Set `BUSINESS_EMAIL` in `.env` to the exact authorized Gmail address.
3. Run `.venv/bin/python -m scripts.connect_gmail` and open the printed URL in a browser **on the same machine**. Grant the requested Gmail send and identity permissions. The callback uses `127.0.0.1:8765`. Check the terminal confirms authorization was saved to `token.json`; a browser success page alone is not sufficient.
4. Existing token files are not overwritten. If reconnecting, first move or revoke the old token as appropriate. `GMAIL_OAUTH_CLIENT_FILE` and `GMAIL_TOKEN_PATH` optionally select other paths. Keep both JSON files private and out of Git.
5. For optional Gmail inbox reading, authorize separately with `python -m scripts.connect_gmail --inbox` and grant the additional read permission. The default Mailpit demo does not need inbox access.

After a user approves a supported plan, `python -m scripts.watch_email_forecasts --outbox gmail` processes approved plan emails through Gmail. This command also processes queued forecasts but does not import an inbox unless `--inbox` is specified. The seed watcher is another separate path that processes new seed emails and defaults to Gmail for approved plan emails. Never point these workers at an uncontrolled recipient dataset.

For plan actions, Gmail sends directly and the database records `outbound_gmail` and the Gmail result; this executor does **not** also capture a Mailpit copy. A separate standalone reminder workflow on **Email drafts** lets a user review a reminder and click **Send with Gmail**. That legacy path attempts a Mailpit copy after Gmail accepts the message; a failed copy does not undo or resend the Gmail message.

If a Gmail send becomes uncertain after claiming, the action may remain `sending` with a pending record. Inspect Gmail Sent and the database and reconcile before retrying. The local shared-token dashboard and current record/label convention are a prototype, not a production delivery ledger. Keep the app private and do not treat an email or payment promise as proof that money arrived.

## Standalone Mailpit reminder

For an existing eligible standalone reminder action, review the exact content and use its returned digest:

```bash
python -m scripts.outbound_reminders ACTION_ID
python -m scripts.outbound_reminders ACTION_ID --send-reviewed REVIEW_DIGEST
```

This sends to local SMTP on `127.0.0.1:1025`, not to Gmail. Changes to the invoice, recipient or body require a fresh review. It is separate from the plan-aware worker above. Resetting agent state may leave prior outbound email records referring to removed action IDs; use a disposable development database and account for this before resetting.
