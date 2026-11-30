"""Google Calendar transport; callers must separately authorize each action."""
import os
from pathlib import Path
from urllib.parse import quote

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

CALENDAR_SCOPE = 'https://www.googleapis.com/auth/calendar.events'


def credentials():
    path = Path(os.getenv('GOOGLE_CALENDAR_TOKEN_PATH', 'calendar_token.json'))
    if not path.is_file():
        raise RuntimeError('Google Calendar is not connected')
    creds = Credentials.from_authorized_user_file(str(path), [CALENDAR_SCOPE])
    if not creds.valid:
        if not creds.refresh_token:
            raise RuntimeError('Google Calendar authorization expired')
        creds.refresh(Request())
    return creds


class CalendarClient:
    """Thin transport, not a plan executor; never call from untrusted model output."""
    def __init__(self, calendar_id='primary'):
        self.calendar_id = calendar_id

    def _request(self, method, event_id=None, data=None):
        token = credentials().token
        url = 'https://www.googleapis.com/calendar/v3/calendars/' + quote(self.calendar_id, safe='') + '/events'
        if event_id:
            url += '/' + quote(event_id, safe='')
        response = requests.request(method, url, headers={'Authorization': f'Bearer {token}'},
                                    json=data, timeout=20, allow_redirects=False)
        response.raise_for_status()
        return None if response.status_code == 204 else response.json()

    def create(self, event): return self._request('POST', data=event)
    def update(self, event_id, event): return self._request('PATCH', event_id, event)
    def delete(self, event_id): return self._request('DELETE', event_id)
