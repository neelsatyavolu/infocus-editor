"""Read-only access to the Portal's Postgres (Prisma tables, camelCase quoted identifiers).

The session is read-only twice over: the server-side default for every transaction, and psycopg's own flag.
Pass the non-pooled DIRECT_URL; the DSN is never printed.
"""
from __future__ import annotations

from typing import Any, Callable

import psycopg
from psycopg.rows import dict_row

READ_ONLY_OPTION = "-c default_transaction_read_only=on"


def connect(dsn: str, connect: Callable[..., Any] = psycopg.connect) -> Any:
    conn = connect(dsn, options=READ_ONLY_OPTION, row_factory=dict_row)
    conn.read_only = True
    return conn


def fetch_jobs(conn: Any, start: str, end: str) -> list[dict]:
    return conn.execute(
        'SELECT * FROM "ShowEditJob" WHERE "showDate" BETWEEN %s AND %s ORDER BY "showDate", "createdAt"',
        (start, end)).fetchall()


def fetch_publications(conn: Any, start: str, end: str) -> list[dict]:
    return conn.execute(
        'SELECT "showDate", "status", "nasPath", "title", "publishAt", "videoId", "lastError" '
        'FROM "ShowPublication" WHERE "showDate" BETWEEN %s AND %s ORDER BY "showDate"', (start, end)).fetchall()


def fetch_manual_dates(conn: Any, start: str, end: str) -> set[str]:
    rows = conn.execute('SELECT "showDate" FROM "ShowManualEdit" WHERE "showDate" BETWEEN %s AND %s',
                        (start, end)).fetchall()
    return {r["showDate"] for r in rows}


def fetch_house_rules(conn: Any) -> str | None:
    row = conn.execute('SELECT "houseRules" FROM "ShowEditorSettings" LIMIT 1').fetchone()
    return row["houseRules"] if row else None
