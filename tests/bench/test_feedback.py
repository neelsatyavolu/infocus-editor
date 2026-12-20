from __future__ import annotations

import csv
from pathlib import Path

import pytest

from bench import feedback
from bench.inventory import ShowRecord


def rec(date: str, jobs: tuple = (), hand: bool = False) -> ShowRecord:
    return ShowRecord(date, jobs, None, None, hand, ())


JOB = {"id": "j1", "note": "Use the second take of the open", "error": None, "version": 2,
       "conversation": [{"from": "producer", "text": "Math Club card says Room 885", "version": 1},
                        {"from": "editor", "text": "Fixed the room.", "version": 2}]}
FAILED = {"id": "j2", "note": None, "error": "Stopped after 75 minutes", "version": 1, "conversation": None}


def test_extract_every_source():
    items = feedback.extract([rec("2026-12-02", (JOB, FAILED)), rec("2026-12-11", hand=True)])
    assert [(i.date, i.source) for i in items] == [
        ("2026-12-02", "fix request"), ("2026-12-02", "redo note"), ("2026-12-02", "run error"),
        ("2026-12-11", "hand edit")]
    fix = items[0]
    assert (fix.id, fix.job_id, fix.version, fix.text) == ("2026-12-02/j1/0", "j1", 1, "Math Club card says Room 885")


def test_editor_messages_are_not_feedback():
    items = feedback.extract([rec("2026-12-02", (JOB,))])
    assert all("Fixed the room" not in i.text for i in items)


def read(path: Path) -> list[dict]:
    with path.open() as f:
        return list(csv.DictReader(f))


def test_refresh_keeps_labels(tmp_path: Path):
    sheet = tmp_path / "feedback.csv"
    items = feedback.extract([rec("2026-12-02", (JOB,))])
    feedback.write_sheet(items, sheet)
    rows = read(sheet)
    rows[0]["kinds"] = "card wording or facts"
    with sheet.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    feedback.write_sheet(feedback.extract([rec("2026-12-02", (JOB, FAILED))]), sheet)
    again = read(sheet)
    assert again[0]["kinds"] == "card wording or facts"
    assert len(again) == 3


def labelled(tmp_path: Path, kinds: list[str]) -> Path:
    sheet = tmp_path / "feedback.csv"
    with sheet.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "date", "source", "text", "kinds"])
        w.writeheader()
        for n, k in enumerate(kinds):
            w.writerow({"id": f"d/j/{n}", "date": "d", "source": "fix request", "text": "t", "kinds": k})
    return sheet


def test_count_rejects_unknown_kind(tmp_path: Path):
    with pytest.raises(feedback.FeedbackError, match="d/j/1"):
        feedback.count(labelled(tmp_path, ["audio", "vibes"]))


def test_count_rejects_unlabelled(tmp_path: Path):
    with pytest.raises(feedback.FeedbackError, match="d/j/0"):
        feedback.count(labelled(tmp_path, [""]))


def test_count_splits_semicolons(tmp_path: Path):
    assert feedback.count(labelled(tmp_path, ["name bar;audio", "audio"])) == {"audio": 2, "name bar": 1}
