"""One record per show date: its jobs, what aired and whether a producer finished it by hand."""
from __future__ import annotations

import csv
import dataclasses
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ShowRecord:
    date: str
    jobs: tuple[dict, ...]
    aired_job_id: str | None
    publication: dict | None
    hand_edited: bool
    recording_paths: tuple[str, ...]


@dataclass(frozen=True)
class InventoryRow:
    date: str
    jobs: int
    versions: int
    fix_rounds: int
    status: str
    aired: str
    video_id: str
    aired_from: str
    hand_edited: bool
    cost_usd: float | None
    run_minutes: float | None
    error: str


def _aired(pub: dict | None) -> bool:
    return bool(pub and pub.get("videoId"))


def build_records(jobs: list[dict], publications: list[dict], manual_dates: set[str]) -> list[ShowRecord]:
    by_date: dict[str, list[dict]] = {}
    for j in jobs:
        by_date.setdefault(j["showDate"], []).append(j)
    pubs = {p["showDate"]: p for p in publications}
    records = []
    for date in sorted(set(by_date) | set(pubs) | set(manual_dates)):
        date_jobs = sorted(by_date.get(date, []), key=lambda j: j["createdAt"])
        pub = pubs.get(date)
        aired_job = next((j for j in date_jobs if pub and j.get("outputNasPath") == pub.get("nasPath")), None)
        hand = date in manual_dates or (pub is not None and aired_job is None)
        paths: list[str] = []
        for j in date_jobs:
            for p in j.get("sourcePaths") or []:
                path = p["path"] if isinstance(p, dict) else p  # the Portal stores {path, role}
                if path not in paths:
                    paths.append(path)
        records.append(ShowRecord(date, tuple(date_jobs), None if hand else (aired_job or {}).get("id"),
                                  pub, hand, tuple(paths)))
    return records


def _minutes(job: dict) -> float | None:
    start, end = job.get("claimedAt"), job.get("finishedAt")
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None
    return round((end - start).total_seconds() / 60, 2)


def _row(rec: ShowRecord) -> InventoryRow:
    last = rec.jobs[-1] if rec.jobs else {}
    aired_job = next((j for j in rec.jobs if j["id"] == rec.aired_job_id), None)
    if not _aired(rec.publication):
        aired_from = "none"
    elif rec.hand_edited:
        aired_from = "hand edit"
    else:
        aired_from = f"editor v{aired_job['version']}" if aired_job else "none"
    fixes = sum(1 for j in rec.jobs for m in (j.get("conversation") or []) if m.get("from") == "producer")
    costs = [j["costUsd"] for j in rec.jobs if j.get("costUsd") is not None]
    return InventoryRow(
        date=rec.date, jobs=len(rec.jobs), versions=sum(j.get("version") or 0 for j in rec.jobs), fix_rounds=fixes,
        status=last.get("status", ""), aired="yes" if _aired(rec.publication) else "no",
        video_id=(rec.publication or {}).get("videoId") or "", aired_from=aired_from, hand_edited=rec.hand_edited,
        cost_usd=round(sum(costs), 2) if costs else None, run_minutes=_minutes(last) if last else None,
        error=(last.get("error") or "")[:200])


def to_rows(records: list[ShowRecord]) -> list[InventoryRow]:
    return [_row(r) for r in records]


def write_csv(rows: list[InventoryRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [f.name for f in dataclasses.fields(InventoryRow)]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: "" if v is None else v for k, v in dataclasses.asdict(r).items()})


def record_to_json(rec: ShowRecord) -> dict[str, Any]:
    return dataclasses.asdict(rec)


def record_from_json(d: dict[str, Any]) -> ShowRecord:
    return ShowRecord(d["date"], tuple(d["jobs"]), d["aired_job_id"], d["publication"], d["hand_edited"],
                      tuple(d["recording_paths"]))
