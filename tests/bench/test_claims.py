from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pytest

from bench import claims
from bench.inventory import ShowRecord
from editor.portal import parse_claim

JOB = "job1"
LOG = ("2026-12-03 21:03:14.000 INFO    editor.prepare: download Package Storage/Cycle 2/Cars/Final Cut/CARS.mp4"
       " -> /Users/student/InFocusEditor/jobs/2026-12-04-job1/packages/01-CARS.mp4: 120.0 MB in 2.0 s (60.0 MB/s)\n")
BRIEF = {"jobId": JOB, "kind": "edit", "showDate": "2026-12-04", "filmedOn": "2026-12-03", "version": 1,
         "anchors": ["Sam", "Bill"], "announcements": ["Swim meeting Monday"], "submissions": [{"text": "x"}],
         "pastCards": [], "roster": ["Sam Lee"], "note": None, "recomposite": False,
         "packages": [{"title": "Cars", "localPath": "/Users/student/InFocusEditor/jobs/x/packages/01-CARS.mp4",
                       "toss": None}],
         "intros": {"christmas": "InFocus Intro Christmas 2026.mp4"}}


def _bundle(show: Path, version: int = 1, brief: dict | None = None, log: str = LOG) -> None:
    (show / "debug").mkdir(parents=True, exist_ok=True)
    with tarfile.open(show / "debug" / f"{JOB}-v{version}-abc.tar.gz", "w:gz") as t:
        for name, text in (("brief.json", json.dumps(brief or BRIEF)), ("logs/editor.log", log)):
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def _record() -> ShowRecord:
    job = {"id": JOB, "showDate": "2026-12-04", "version": 2, "note": None, "recomposite": False,
           "sourcePaths": [{"path": "Shows/InFocus Show 12-04-2026 Center.mov", "role": "M"}]}
    return ShowRecord("2026-12-04", (job,), JOB, {"videoId": "v"}, False, ())


def _show(tmp_path: Path) -> Path:
    show = tmp_path / "2026-12-04"
    (show / "recordings").mkdir(parents=True)
    (show / "recordings" / "InFocus Show 12-04-2026 Center.mov").write_bytes(b"m" * 10)
    (show / "packages").mkdir()
    (show / "packages" / "01-CARS.mp4").write_bytes(b"p" * 4)
    return show


def test_first_edit_claim_parses_and_points_at_the_corpus(tmp_path: Path):
    show = _show(tmp_path)
    _bundle(show)
    _bundle(show, version=2, brief={**BRIEF, "kind": "fix", "version": 2})
    raw = claims.first_edit(show, _record(), "Rule one.")
    claim = parse_claim(raw)
    assert (claim.kind, claim.version, claim.show_date) == ("edit", 1, "2026-12-04")
    brief = raw["brief"]
    assert brief["sources"] == [{"path": "Shows/InFocus Show 12-04-2026 Center.mov", "role": "M", "order": 0}]
    assert brief["packages"] == [{"title": "Cars", "nasPath": "Package Storage/Cycle 2/Cars/Final Cut/CARS.mp4",
                                  "toss": None}]
    assert (brief["anchors"], brief["houseRules"], brief["intros"]) == (["Sam", "Bill"], "Rule one.",
                                                                       BRIEF["intros"])
    assert brief["outputNasPath"].startswith("Package Storage/Shows/2026-12-04/bench/")
    assert [(d["path"], d["url"], d["size"]) for d in raw["downloads"]] == [
        ("Shows/InFocus Show 12-04-2026 Center.mov", str(show / "recordings" / "InFocus Show 12-04-2026 Center.mov"), 10),
        ("Package Storage/Cycle 2/Cars/Final Cut/CARS.mp4", str(show / "packages" / "01-CARS.mp4"), 4)]


def test_missing_package_is_named(tmp_path: Path):
    show = _show(tmp_path)
    (show / "packages" / "01-CARS.mp4").unlink()
    _bundle(show)
    with pytest.raises(claims.ClaimError, match="01-CARS.mp4"):
        claims.first_edit(show, _record(), "")


def test_no_v1_bundle(tmp_path: Path):
    show = _show(tmp_path)
    _bundle(show, version=2)
    with pytest.raises(claims.ClaimError, match="no v1 bundle"):
        claims.first_edit(show, _record(), "")


def test_missing_recording_is_named(tmp_path: Path):
    show = _show(tmp_path)
    (show / "recordings" / "InFocus Show 12-04-2026 Center.mov").unlink()
    _bundle(show)
    with pytest.raises(claims.ClaimError, match="Center.mov"):
        claims.first_edit(show, _record(), "")
