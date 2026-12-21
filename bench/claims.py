"""Each show's first-edit claim, rebuilt from the corpus so the bench can run the real editor on it.

The claim is what the Portal sent the studio Mac for the aired job's version 1:
- the Portal fields come from that run's own brief.json (which copies them);
- the recordings and their roles come from the job row;
- the package Drive paths come from the run's editor.log downloads;
- the house rules are today's (the only copy kept).

Downloads point at the corpus files, and the output paths name a bench folder that only the fake Portal sees.
"""
from __future__ import annotations

import json
import tarfile
from pathlib import Path
from typing import Any

from bench.collect import package_downloads
from bench.inventory import ShowRecord
from bench.keys import bundle_for_version

COPIED = ("filmedOn", "anchors", "announcements", "submissions", "pastCards", "roster", "note", "recomposite",
          "intros")


class ClaimError(Exception):
    pass


def _read(tar: Path) -> tuple[dict[str, Any], str]:
    with tarfile.open(tar) as t:
        brief = t.extractfile("brief.json")
        log = t.extractfile("logs/editor.log")
        if brief is None or log is None:
            raise ClaimError(f"{tar.name} has no brief.json or editor.log")
        return json.load(brief), log.read().decode(errors="replace")


def _download(path: str, local: Path) -> dict[str, Any]:
    if not local.is_file():
        raise ClaimError(f"{local.name} is not in the corpus")
    return {"path": path, "url": str(local), "size": local.stat().st_size}


def first_edit(show: Path, record: ShowRecord, house_rules: str) -> dict[str, Any]:
    job = next((j for j in record.jobs if j["id"] == record.aired_job_id), None)
    if job is None or not job.get("sourcePaths"):
        raise ClaimError("no aired job with recordings")
    tar = bundle_for_version(show, job["id"], 1)
    if tar is None:
        raise ClaimError("no v1 bundle")
    v1, log = _read(tar)
    drive_by_name = {name: drive for drive, name in package_downloads(log)}
    sources = [{"path": s["path"], "role": s.get("role") or "auto", "order": i}
               for i, s in enumerate(job["sourcePaths"])]
    downloads = [_download(s["path"], show / "recordings" / Path(s["path"]).name)
                 for s in sources if s["role"] != "ignore"]
    packages = []
    for p in v1.get("packages") or []:
        name = Path(p["localPath"]).name
        if name not in drive_by_name:
            raise ClaimError(f"package {name} has no download line in the v1 log")
        packages.append({"title": p.get("title") or "", "nasPath": drive_by_name[name], "toss": p.get("toss")})
        downloads.append(_download(drive_by_name[name], show / "packages" / name))
    out_dir = f"Package Storage/Shows/{record.date}/bench"
    brief = {"jobId": job["id"], "showDate": record.date, "version": 1, "sources": sources, "packages": packages,
             **{k: v1.get(k) for k in COPIED}, "houseRules": house_rules,
             "outputNasPath": f"{out_dir}/InFocus Show {record.date}-bench.mp4",
             "posterNasPath": f"{out_dir}/InFocus Show {record.date}-bench.poster.jpg"}
    return {"kind": "edit", "job": {"id": job["id"], "showDate": record.date, "version": 1, "attempt": 0,
                                    "status": "RUNNING"}, "brief": brief, "downloads": downloads}
