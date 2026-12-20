"""Pull one show's files into `<corpus>/<date>/`: recordings, the aired file, every run's debug bundle."""
from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable

from bench import nas
from bench.inventory import ShowRecord

MIN_FREE = 50 * 1024 ** 3


class CollectError(Exception):
    pass


@dataclass(frozen=True)
class Transfer:
    drive_path: str
    dest: Path


def recordings_by_date(date: str, names: list[str]) -> list[str]:
    """Switcher recordings named for this date, for shows that never had an editor job."""
    year, month, day = date.split("-")
    stamp = f"{month}-{day}-{year}"
    return [f"Shows/{n}" for n in names if stamp in n and n.lower().endswith(".mov")]


def _name(drive_path: str) -> str:
    return PurePosixPath(drive_path).name


def plan_show(record: ShowRecord, root: Path) -> list[Transfer]:
    show = root / record.date
    out = [Transfer(p, show / "recordings" / _name(p)) for p in record.recording_paths]
    if record.publication and record.publication.get("nasPath"):
        path = record.publication["nasPath"]
        out.append(Transfer(path, show / f"aired{PurePosixPath(path).suffix or '.mp4'}"))
    for job in record.jobs:
        for log in (job.get("checks") or {}).get("debugLogs") or []:
            out.append(Transfer(log["path"], show / "debug" / _name(log["path"])))
    return out


def _youtube(video_id: str, show: Path, run: Callable[..., subprocess.CompletedProcess]) -> None:
    proc = run(["yt-dlp", "-q", "-f", "bv*+ba/b", "--merge-output-format", "mp4", "-o", str(show / "aired.%(ext)s"),
                f"https://youtu.be/{video_id}"], check=False)
    if proc.returncode != 0:
        raise CollectError(f"{show.name}: the aired file is gone from the NAS and yt-dlp failed")


def collect_show(record: ShowRecord, root: Path, locate=nas.locate, pull=nas.pull, free=shutil.disk_usage,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
    show = root / record.date
    transfers = plan_show(record, root)
    found = locate([t.drive_path for t in transfers])
    todo = [t for t in transfers if t.drive_path in found
            and not (t.dest.exists() and t.dest.stat().st_size == found[t.drive_path].size)]
    need = sum(found[t.drive_path].size for t in todo)
    show.mkdir(parents=True, exist_ok=True)
    if free(show).free - need < MIN_FREE:
        raise CollectError(f"{record.date}: pulling {need / 1024 ** 3:.1f} GB would leave under 50 GB free")
    for t in todo:
        pull(found[t.drive_path], t.dest)
    aired_source = "nas"
    pub = record.publication or {}
    if pub.get("nasPath") and pub["nasPath"] not in found:
        if not pub.get("videoId"):
            raise CollectError(f"{record.date}: the aired file is gone and there is no YouTube video")
        _youtube(pub["videoId"], show, run)
        aired_source = "youtube"
    missing = [t.drive_path for t in transfers if t.drive_path not in found and t.drive_path != pub.get("nasPath")]
    meta = {**dataclasses.asdict(record), "aired_source": aired_source, "missing": missing}
    (show / "show.json").write_text(json.dumps(meta, indent=1, default=str))
    convo = [{"job": j["id"], **m} for j in record.jobs for m in (j.get("conversation") or [])]
    (show / "conversation.json").write_text(json.dumps(convo, indent=1, default=str))
