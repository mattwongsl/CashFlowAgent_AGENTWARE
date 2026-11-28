"""Apply db/schema.sql to the Supabase Postgres database.

Usage:  python -m db.apply_schema
"""
from __future__ import annotations

from pathlib import Path

from db.connection import get_connection

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def apply_schema() -> None:
    """Execute schema.sql in a single transaction."""
    sql = SCHEMA_PATH.read_text()
    with get_connection() as conn:
        conn.execute(sql)
    print(f"Applied {SCHEMA_PATH} OK.")


if __name__ == "__main__":
    apply_schema()
