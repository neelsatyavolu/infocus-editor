"""What producers said and did about each edit, as a sheet to label by kind, then counted.

Items: every producer fix request, every Redo note, every failed run's error, and one per hand-edited show.
Labels are written by a person (or the agent running the plan) in the `kinds` column, `;` between several.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from bench.inventory import ShowRecord

KINDS = ("cut placement", "take choice", "card wording or facts", "name bar", "old graphic showing", "audio",
         "green screen or seating", "intro or outro", "timing or length", "failed or stuck run", "other")
FIELDS = ["id", "date", "source", "text", "kinds"]


class FeedbackError(Exception):
    pass


@dataclass(frozen=True)
class Item:
    id: str
    date: str
    job_id: str | None
    version: int | None
    source: str  # fix request | redo note | hand edit | run error
    text: str


def _job_items(date: str, job: dict) -> list[Item]:
    out = [Item(f"{date}/{job['id']}/{n}", date, job["id"], m.get("version"), "fix request", m.get("text", ""))
           for n, m in enumerate(job.get("conversation") or []) if m.get("from") == "producer"]
    if job.get("note"):
        out.append(Item(f"{date}/{job['id']}/note", date, job["id"], job.get("version"), "redo note", job["note"]))
    if job.get("error"):
        out.append(Item(f"{date}/{job['id']}/error", date, job["id"], job.get("version"), "run error", job["error"]))
    return out


def extract(records: list[ShowRecord]) -> list[Item]:
    items: list[Item] = []
    for rec in records:
        for job in rec.jobs:
            items += _job_items(rec.date, job)
        if rec.hand_edited:
            items.append(Item(f"{rec.date}/hand", rec.date, None, None, "hand edit",
                              f"{rec.date} aired a hand edit, not the editor's cut"))
    return items


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_sheet(items: list[Item], path: Path) -> None:
    labels = {r["id"]: r.get("kinds", "") for r in _read(path)}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for i in items:
            w.writerow({"id": i.id, "date": i.date, "source": i.source, "text": i.text, "kinds": labels.get(i.id, "")})


def count(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in _read(path):
        kinds = [k.strip() for k in (row.get("kinds") or "").split(";") if k.strip()]
        bad = [k for k in kinds if k not in KINDS]
        if not kinds or bad:
            raise FeedbackError(f"{row['id']}: kinds must be some of KINDS, got {row.get('kinds')!r}")
        for k in kinds:
            counts[k] = counts.get(k, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
