# Generate forecast reminder drafts

This is an integration starting point for **invoice reminders**, not a worker
for the unfinished forecasting table. The forecasting agent (or a developer)
must first create an `actions` row with `type=reminder`, `target_type=invoice`,
the invoice ID in `target_id`, `status=proposed`, and `draft_text=NULL`. When
available, `details.priority=urgent` selects a firmer respectful tone. Invoices
over 30 days overdue also receive that tone. Other reminders are polite and
professional. No new database table or migration is introduced.

`app/draft_generation/forecast_adapter.py` is the integration boundary for the
new forecast table. Once its actual schema is agreed, implement a mapping from
its rows to the existing action and invoice IDs. Do not infer unsupported terms,
and decide with the forecast developer how and when actions are generated and
deduplicated. This code does not poll the new table or call the forecast agent.

`app/draft_generation/provider.py` is the provider boundary. Its configurable
adapter expects an **OpenAI-compatible chat-completions** request/response;
the actual Adaptation Labs endpoint, model identifier, and API compatibility
have not been verified. Confirm them with that provider. Configure locally:

```dotenv
DRAFT_LLM_ENDPOINT=https://YOUR_PROVIDER_CHAT_COMPLETIONS_ENDPOINT
DRAFT_LLM_MODEL=YOUR_DEEPSEEK_MODEL_ID
DRAFT_LLM_API_KEY=YOUR_PRIVATE_API_KEY
```

Never commit a real API key. Generating a draft sends the customer's name,
invoice number, due date, amount, and urgency context to that external provider;
the recipient address and full invoice record are not included. Confirm the
provider's handling of this business data before use. Calls can incur charges.

Given a suitable existing action and configured database and provider, run:

```bash
python -m scripts.generate_reminder_draft ACTION_ID
```

The service sends a limited set of database facts to the provider, saves the
generated body into `actions.draft_text`, and sets the status to
`awaiting_approval`. It does not send email. Existing draft text is never
overwritten. The dashboard's Email drafts page lists the result; select Review
to inspect the recipient, subject, and generated body before sending. Models
can invent facts despite the prompt: the reviewer must check the content.

The existing `event_log` records a fingerprint of the action, invoice,
recipient and generated body. Preview checks that fingerprint, so changed
financial details, recipient or text invalidate the draft. The snapshot and
action update are separate database writes; an interrupted attempt can leave
an inert snapshot log, and a retry does not overwrite an existing draft. This
is not a production audit or durable delivery ledger. Gmail integration and its
separate reconciliation limitations are documented in OUTBOUND_EMAIL.md.
