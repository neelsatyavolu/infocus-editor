"""Answer keys for shows that aired the editor's own cut: that version's edl.json, with show bounds.

`intro_end` / `outro_start` are the first source segment's `in` and the last one's `out`, in aired order (the
same as min/max for one recording, and still right when a show joins several). Such a key is the old editor's
output, acceptable but not necessarily best, so cuts are scored with a 1 s tolerance (spec: "Answer keys that
are the editor's own cut").
"""
from __future__ import annotations

import json
import tarfile
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from bench.inventory import ShowRecord

EDITOR_TOLERANCE_FRAMES = 60
BUNDLE_FILES = {"edl": "show/edl.json", "brief": "brief.json", "recordings": "show/recordings.json",
                "result": "result.json"}


def bundle_for_version(show: Path, job_id: str, version: int) -> Path | None:
    found = list((show / "debug").glob(f"{job_id}-v{version}-*.tar.gz"))
    stamp = lambda p: int(p.name[len(f"{job_id}-v{version}-"):-len(".tar.gz")], 36)  # noqa: E731
    return max(found, key=stamp) if found else None


def read_bundle(tar: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    with tarfile.open(tar) as t:
        names = set(t.getnames())
        for key, name in BUNDLE_FILES.items():
            member = t.extractfile(name) if name in names else None
            out[key] = json.loads(member.read()) if member else None
    return out


def editor_key(bundle: dict[str, Any], record: ShowRecord) -> dict[str, Any]:
    edl = bundle["edl"]
    job = next(j for j in record.jobs if j["id"] == record.aired_job_id)
    sources = [s for s in edl["segments"] if s.get("kind") == "source"]
    key = {**edl, "intro_end": sources[0]["in"], "outro_start": sources[-1]["out"],
           "origin": f"editor v{job['version']}", "cut_tolerance_frames": EDITOR_TOLERANCE_FRAMES}
    if sources[0].get("recording"):
        key |= {"intro_recording": sources[0]["recording"], "outro_recording": sources[-1]["recording"]}
    return key


def claim_for(brief: dict[str, Any], record: ShowRecord) -> dict[str, Any]:
    job = next((j for j in record.jobs if j["id"] == record.aired_job_id), {"id": brief.get("jobId")})
    return {"kind": "edit", "job": {"id": job["id"], "showDate": record.date, "version": 1, "attempt": 0,
                                    "status": "RUNNING"}, "brief": brief, "downloads": []}


def write_key(show: Path, key: dict[str, Any], claim: dict[str, Any]) -> None:
    golden = show / "golden"
    golden.mkdir(parents=True, exist_ok=True)
    (golden / "expected.json").write_text(json.dumps(key, indent=2))
    (golden / "claim.json").write_text(json.dumps(claim, indent=2))


def edl_seconds(edl: dict[str, Any], file_seconds: Callable[[str], float]) -> float:
    """Total length of the edit list: source frames at the edl's fps plus each file segment's length."""
    fps = Fraction(edl.get("fps", "60000/1001"))
    total = 0.0
    for s in edl["segments"]:
        if s.get("kind") == "source":
            total += float((s["out"] - s["in"]) / fps)
        elif s.get("kind") == "file":
            total += file_seconds(s["path"])
    return total


def ffprobe_seconds(path: Path) -> float:
    import subprocess
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout
    return float(out.strip())


def file_resolver(show: Path, package_dir: Path) -> Callable[[str], float]:
    """Length of an edl file segment: `{PACKAGE}/…` from the local package, a job's packages/ from the corpus."""
    def seconds(path: str) -> float:
        local = (package_dir / path.removeprefix("{PACKAGE}/") if path.startswith("{PACKAGE}/")
                 else show / "packages" / Path(path).name)
        if not local.exists():
            raise FileNotFoundError(local)
        return ffprobe_seconds(local)
    return seconds


def aired_file(show: Path) -> Path | None:
    """The one finished aired file; None when there's none, only partial downloads, or more than one."""
    import re
    done = [p for p in show.glob("aired.*") if p.suffix != ".part" and not re.fullmatch(r"aired\.f\d+\..+", p.name)]
    return done[0] if len(done) == 1 else None


def length_gap(edl: dict[str, Any], file_seconds: Callable[[str], float], aired: Path) -> float | None:
    """Edit-list length minus the aired file's; None when a file segment isn't here to measure."""
    try:
        return edl_seconds(edl, file_seconds) - ffprobe_seconds(aired)
    except FileNotFoundError:
        return None
