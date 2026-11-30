"""Allow dashboard writes from its own origin and explicitly configured frontends."""
import os

from fastapi import HTTPException, Request


ORIGINS = [origin.strip() for origin in os.getenv(
    'DASHBOARD_CORS_ORIGINS', 'http://localhost:5173,http://127.0.0.1:5173'
).split(',') if origin.strip()]


def check_origin(request: Request) -> None:
    origin = request.headers.get('origin')
    own_origin = f'{request.url.scheme}://{request.url.netloc}'
    if origin and origin != own_origin and origin not in ORIGINS:
        raise HTTPException(403, 'Origin is not allowed')
