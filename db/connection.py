"""Direct Postgres connection for admin scripts (schema, reset, bulk seeding).

Only db/* and seed/seed.py use this. Application code must go through app/db.py.
"""
from __future__ import annotations

import os
import sys

import psycopg
from dotenv import load_dotenv


def get_connection() -> psycopg.Connection:
    """Open a psycopg connection using SUPABASE_DB_URL from .env (fails with a clear message)."""
    load_dotenv()
    url = (os.getenv("SUPABASE_DB_URL") or "").strip()
    if not url:
        sys.exit("SUPABASE_DB_URL is not set. Copy .env.example to .env and fill it in "
                 "(Supabase → Project Settings → Database → Connection string → URI).")
    try:
        return psycopg.connect(url, connect_timeout=15, prepare_threshold=None)
    except psycopg.OperationalError as exc:
        sys.exit(f"Could not connect to SUPABASE_DB_URL: {exc}\n"
                 "Tip: if the direct connection fails (IPv6-only), use the *Session pooler* URI instead.")
