# Google Calendar groundwork

`app/calendar_client.py` is a transport with create, update, and delete
operations. It is not wired to forecast plans, user approval, or automatic
execution. No calendar events are changed by the current agent.

To connect later, enable Google Calendar API in the Google Cloud project and
run `python -m scripts.connect_calendar` using the existing Desktop OAuth
client `credentials.json`. The authorization link must be opened on the same
machine. The script saves a separate private `calendar_token.json`; do not
commit or share it. The token grants calendar event access. Revoke access in
your Google account to disconnect. Restricted networks must allow Google's
OAuth and `www.googleapis.com` hosts.

Before wiring plan actions to this transport, persist event IDs and exact
approved terms, decide which dates the agent owns, verify the calendar account,
handle conflicting edits and ambiguous responses, and provide auditable
approval and retry behavior. The model must not call the transport directly.
