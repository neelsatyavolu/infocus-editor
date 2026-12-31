from __future__ import annotations

import json
import subprocess
from collections import namedtuple
from pathlib import Path

import pytest

from bench import collect, nas
from bench.inventory import ShowRecord

GB = 1024 ** 3
Usage = namedtuple("Usage", "total used free")


def record(date: str = "2026-12-04", recordings=("Shows/InFocus Show 12-04-2026 Center.mov",
                                                 "Shows/InFocus Show 12-04-2026 Left.mov")) -> ShowRecord:
    logs = [{"version": 1, "path": f"Package Storage/Shows/{date}/editor-logs/j1-v1-a.tar.gz", "at": "x"},
            {"version": 2, "path": f"Package Storage/Shows/{date}/editor-logs/j1-v2-b.tar.gz", "at": "y"}]
    job = {"id": "j1", "showDate": date, "checks": {"debugLogs": logs},
           "conversation": [{"from": "producer", "text": "move the cut"}]}
    pub = {"showDate": date, "nasPath": f"Package Storage/Shows/{date}/InFocus Show {date}-b.mp4", "videoId": "yt1"}
    return ShowRecord(date, (job,), "j1", pub, False, tuple(recordings))


def test_plan_show_targets(tmp_path: Path):
    transfers = collect.plan_show(record(), tmp_path)
    dests = sorted(str(t.dest.relative_to(tmp_path)) for t in transfers)
    assert dests == ["2026-12-04/aired.mp4", "2026-12-04/debug/j1-v1-a.tar.gz", "2026-12-04/debug/j1-v2-b.tar.gz",
                     "2026-12-04/recordings/InFocus Show 12-04-2026 Center.mov",
                     "2026-12-04/recordings/InFocus Show 12-04-2026 Left.mov"]


def test_recordings_by_date_for_shows_without_a_job():
    names = ["InFocus Show 12-11-2026 Center.mov", "InFocus Show 12-09-2026 Left.mov", "InFocus Show Right (30).mov",
             "InFocus Show 10-09-2026EDITED.mp4", "InFocus Show 10-09-2026.mov"]
    assert collect.recordings_by_date("2026-12-11", names) == ["Shows/InFocus Show 12-11-2026 Center.mov"]
    assert collect.recordings_by_date("2026-10-09", names) == ["Shows/InFocus Show 10-09-2026.mov"]


def fakes(sizes: dict[str, int], free_gb: float = 500):
    pulled: list[str] = []

    def locate(paths, run=None):
        return {p: nas.Remote(f"/nas/{p}", sizes[p]) for p in paths if p in sizes}

    def pull(remote, dest, run=None, wait=None):
        pulled.append(remote.path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x" * remote.size)
        return dest

    def free(path):
        return Usage(0, 0, int(free_gb * GB))

    return pulled, locate, pull, free


def all_sizes(rec: ShowRecord, size: int = 3) -> dict[str, int]:
    return {t.drive_path: size for t in collect.plan_show(rec, Path("/unused"))}


def test_collect_skips_files_already_complete(tmp_path: Path):
    rec = record()
    pulled, locate, pull, free = fakes(all_sizes(rec))
    done = tmp_path / "2026-12-04" / "aired.mp4"
    done.parent.mkdir(parents=True)
    done.write_bytes(b"xxx")
    collect.collect_show(rec, tmp_path, locate=locate, pull=pull, free=free)
    assert len(pulled) == 4
    assert not any(p.endswith(".mp4") for p in pulled)


def test_collect_refuses_when_disk_would_drop_below_50gb(tmp_path: Path):
    rec = record()
    sizes = {k: 4 * GB for k in all_sizes(rec)}  # 5 files, 20 GB
    pulled, locate, pull, free = fakes(sizes, free_gb=60)
    with pytest.raises(collect.CollectError, match="2026-12-04"):
        collect.collect_show(rec, tmp_path, locate=locate, pull=pull, free=free)
    assert pulled == []


def test_collect_writes_show_and_conversation_json(tmp_path: Path):
    rec = record()
    _, locate, pull, free = fakes(all_sizes(rec))
    collect.collect_show(rec, tmp_path, locate=locate, pull=pull, free=free)
    convo = json.loads((tmp_path / "2026-12-04" / "conversation.json").read_text())
    assert convo == [{"job": "j1", "from": "producer", "text": "move the cut"}]
    show = json.loads((tmp_path / "2026-12-04" / "show.json").read_text())
    assert show["date"] == "2026-12-04" and show["aired_source"] == "nas"


def test_collect_falls_back_to_youtube(tmp_path: Path):
    rec = record()
    sizes = all_sizes(rec)
    del sizes[rec.publication["nasPath"]]
    _, locate, pull, free = fakes(sizes)
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0)

    collect.collect_show(rec, tmp_path, locate=locate, pull=pull, free=free, run=run)
    assert calls[0][0] == "yt-dlp" and calls[0][-1] == "https://youtu.be/yt1"
    show = json.loads((tmp_path / "2026-12-04" / "show.json").read_text())
    assert show["aired_source"] == "youtube"


LOG = """2026-12-03 21:03:20.246 INFO    editor.prepare: download Shows/InFocus Show 12-04-2026 Center.mov -> /Users/student/InFocusEditor/jobs/x/src/01.mov: 566.5 MB in 6.4 s (89.1 MB/s)
2026-12-03 21:03:38.856 INFO    editor.prepare: download Package Storage/Cycle 2/Cars and Crossaints/Final Cut/CARS & CROSSAINTS - IC4.mp4 -> /Users/student/InFocusEditor/jobs/x/packages/01-CARS _ CROSSAINTS - IC4.mp4: 647.0 MB in 6.7 s (96.3 MB/s)
"""


def test_package_downloads_from_editor_log():
    assert collect.package_downloads(LOG) == [
        ("Package Storage/Cycle 2/Cars and Crossaints/Final Cut/CARS & CROSSAINTS - IC4.mp4",
         "01-CARS _ CROSSAINTS - IC4.mp4")]


def test_plan_packages_land_in_packages_folder(tmp_path: Path):
    rec = record()
    transfers = collect.plan_packages(rec, tmp_path, [("Package Storage/Cycle 2/a.mp4", "01-a.mp4")])
    assert transfers == [collect.Transfer("Package Storage/Cycle 2/a.mp4", tmp_path / "2026-12-04/packages/01-a.mp4")]


def test_collect_pulls_packages_named_in_bundles(tmp_path: Path):
    import io
    import tarfile
    rec = record()
    debug = tmp_path / "2026-12-04" / "debug"
    debug.mkdir(parents=True)
    data = LOG.encode()
    with tarfile.open(debug / "j1-v1-a.tar.gz", "w:gz") as t:
        info = tarfile.TarInfo("logs/editor.log")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    sizes = all_sizes(rec)
    sizes[f"Package Storage/Shows/2026-12-04/editor-logs/j1-v1-a.tar.gz"] = (debug / "j1-v1-a.tar.gz").stat().st_size
    pkg = "Package Storage/Cycle 2/Cars and Crossaints/Final Cut/CARS & CROSSAINTS - IC4.mp4"
    sizes[pkg] = 7
    pulled, locate, pull, free = fakes(sizes)
    collect.collect_show(rec, tmp_path, locate=locate, pull=pull, free=free)
    assert (tmp_path / "2026-12-04" / "packages" / "01-CARS _ CROSSAINTS - IC4.mp4").stat().st_size == 7
    assert f"/nas/{pkg}" in pulled


def test_collect_reports_missing_recordings(tmp_path: Path):
    rec = record()
    sizes = all_sizes(rec)
    del sizes["Shows/InFocus Show 12-04-2026 Left.mov"]
    _, locate, pull, free = fakes(sizes)
    collect.collect_show(rec, tmp_path, locate=locate, pull=pull, free=free)
    show = json.loads((tmp_path / "2026-12-04" / "show.json").read_text())
    assert show["missing"] == ["Shows/InFocus Show 12-04-2026 Left.mov"]
