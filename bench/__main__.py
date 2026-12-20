"""`uv run python -m bench <command>`: build the semester corpus step by step."""
from __future__ import annotations

import argparse
import json
import os
import sys

from bench.paths import corpus_root

SEMESTER = ("2026-08-01", "2026-12-31")


def _dsn() -> str:
    dsn = os.environ.get("PORTAL_DATABASE_URL")
    if not dsn:
        sys.exit("Set PORTAL_DATABASE_URL to the Portal's DIRECT_URL (it is never printed).")
    return dsn


def cmd_inventory(args: argparse.Namespace) -> None:
    from bench import inventory, portal_db
    with portal_db.connect(_dsn()) as conn:
        jobs = portal_db.fetch_jobs(conn, args.start, args.end)
        pubs = portal_db.fetch_publications(conn, args.start, args.end)
        manual = portal_db.fetch_manual_dates(conn, args.start, args.end)
        rules = portal_db.fetch_house_rules(conn)
    records = inventory.build_records(jobs, pubs, manual)
    root = corpus_root()
    inventory.write_csv(inventory.to_rows(records), root / "inventory.csv")
    (root / "records.json").write_text(
        json.dumps([inventory.record_to_json(r) for r in records], indent=1, default=str))
    (root / "house_rules.txt").write_text(rules or "")
    aired = sum(1 for r in records if r.publication and r.publication.get("videoId"))
    print(f"{len(records)} show dates, {len(jobs)} jobs, {aired} aired → {root / 'inventory.csv'}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="bench")
    sub = parser.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("inventory", help="read the Portal (read-only) and list the semester's shows")
    inv.add_argument("--from", dest="start", default=SEMESTER[0])
    inv.add_argument("--to", dest="end", default=SEMESTER[1])
    inv.set_defaults(func=cmd_inventory)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
