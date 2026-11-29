"""Authorize the local dashboard's Gmail sender in a browser on this machine."""
import os
from pathlib import Path

from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow
from app.gmail_sender import SCOPES, token_path


def main():
    load_dotenv()
    client_file = Path(os.getenv("GMAIL_OAUTH_CLIENT_FILE", "credentials.json"))
    target = token_path()
    if target.exists():
        raise SystemExit("Token file already exists. Revoke or move it before reconnecting.")
    flow = InstalledAppFlow.from_client_secrets_file(str(client_file), SCOPES)
    creds = flow.run_local_server(host="127.0.0.1", port=8765, open_browser=False,
                                  authorization_prompt_message="Open this URL in a browser on this machine: {url}",
                                  access_type="offline", prompt="consent")
    if not creds.refresh_token or not creds.has_scopes(SCOPES):
        raise SystemExit("Google did not grant the required scopes and refresh token; no token saved.")
    # Never overwrite an existing credential file, even on a race.
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as token_file:
        token_file.write(creds.to_json())
    print("Gmail authorization saved. Keep the token file private.")


if __name__ == "__main__":
    main()
