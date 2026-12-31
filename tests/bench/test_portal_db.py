from __future__ import annotations

import os

import pytest

from bench import portal_db

DSN = os.environ.get("PORTAL_DATABASE_URL")
live = pytest.mark.skipif(not DSN, reason="PORTAL_DATABASE_URL not set")


class FakeConn:
    read_only = None


def test_connect_forces_read_only():
    seen: dict = {}
    conn = FakeConn()

    def fake_connect(dsn, **kwargs):
        seen.update(dsn=dsn, **kwargs)
        return conn

    assert portal_db.connect("postgres://x", connect=fake_connect) is conn
    assert "-c default_transaction_read_only=on" in seen["options"]
    from psycopg.rows import dict_row
    assert seen["row_factory"] is dict_row
    assert conn.read_only is True


@pytest.mark.portal
@live
def test_live_portal_rejects_writes():
    import psycopg
    with portal_db.connect(DSN) as conn:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("CREATE TEMP TABLE bench_probe (x int)")


@pytest.mark.portal
@live
def test_live_portal_counts_jobs():
    with portal_db.connect(DSN) as conn:
        jobs = portal_db.fetch_jobs(conn, "2026-08-01", "2026-12-31")
    assert jobs
    assert {"showDate", "conversation", "checks", "outputNasPath"} <= set(jobs[0])
