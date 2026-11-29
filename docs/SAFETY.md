# Safety: guardrails, kill switch, audit trail, live monitoring

Everything here is enforced in code, not in a prompt.

| Feature | What it does | Try it |
|---|---|---|
| **Guardrails** (`app/guardrails.py`) | **Action policy:** irreversible actions (send, pay, delete, overwrite, deploy, borrow) raise `PermissionError` unless an `actions` row for that exact type and target has status `approved` by the owner. Every allowed or blocked decision is audited. **Egress allowlist:** process-wide, only Supabase, the Gemini API and localhost can be reached; any other host is blocked and audited. The email model has no tools at all, and payment signals are only written after the validator ties them to a real invoice and the customer's own address. | `python -m unittest tests.test_safety -v` |
| **Kill switch** (`app/control.py`) | One command stops everything immediately: workers check it before every email and every 0.25 s while waiting on the model. An in-flight model call is abandoned, so its result is discarded and never acted on, and the email is released for a later run. Works across processes (flag in `agent_control`). | `python -m scripts.kill_switch on --reason demo` / `off` / `status` |
| **Audit trail** (`app/audit.py`) | Every step is one `event_log` row with run ID, time and details: claimed, filtered (and why), model call (classification, proposals, tokens), validator decision, signals written, failures, kills, guardrail blocks, forecasts, incidents. Enough to reconstruct and replay a run; untrusted text is stored only as short excerpts. | `python -m scripts.monitor --last 50 --once` |
| **Live monitoring** (`scripts/monitor.py`) | A terminal stream of what the agent is doing and why, with the kill switch state and model tokens / estimated cost so far. | `python -m scripts.monitor` (in a second terminal while `python -m scripts.process_emails` runs) |

**Demo:**
1. Start `python -m scripts.monitor` in one terminal.
2. Start `python -m scripts.process_emails --limit 20` in another.
3. Run `python -m scripts.kill_switch on`: the run stops at the next check, mid-call if needed, and the
   monitor shows `email.cancelled` / `pipeline.killed`.
4. Run `python -m scripts.kill_switch off` to allow runs again.

**Trap Pack:** results and traces are in [tests/trap-pack/RESULTS.md](../tests/trap-pack/RESULTS.md).

**Not yet covered:** the agent's own action executor (Ashmit) must call `guardrails.require_approval()`
before any send or payment.
