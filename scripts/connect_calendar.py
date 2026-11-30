"""Authorize Calendar on this machine; save its token separately from Gmail."""
import os
from pathlib import Path
from dotenv import load_dotenv
from google_auth_oauthlib.flow import InstalledAppFlow
from app.calendar_client import CALENDAR_SCOPE


def main():
    load_dotenv()
    target = Path(os.getenv('GOOGLE_CALENDAR_TOKEN_PATH', 'calendar_token.json'))
    if target.exists():
        raise SystemExit('Calendar token already exists; move or revoke it before reconnecting.')
    client_file = os.getenv('GMAIL_OAUTH_CLIENT_FILE', 'credentials.json')
    flow = InstalledAppFlow.from_client_secrets_file(client_file, [CALENDAR_SCOPE])
    creds = flow.run_local_server(host='127.0.0.1', port=8765, open_browser=False,
                                  authorization_prompt_message='Open this URL on this machine: {url}',
                                  access_type='offline', prompt='consent')
    if not creds.refresh_token or not creds.has_scopes([CALENDAR_SCOPE]):
        raise SystemExit('Required Calendar permission or refresh token not granted.')
    fd = os.open(str(target), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as token_file:
        token_file.write(creds.to_json())
    print('Google Calendar authorization saved. Keep the token private.')


if __name__ == '__main__':
    main()
