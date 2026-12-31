"""Rebuild a finished job from its debug bundle on this Mac, so the pipeline scripts can run on a real show's edit list
with no agent (and no plan usage).

    uv run python -m bench replay --shows <dates> [--out <dir>]

A replay job is `<out>/<date>/`: brief.json, src/ and packages/ (links into the corpus), and show/ with the bundle's
edl.json, recordings.json and analysis JSON, every path pointing here. Bundles hold no media, so a card image that
isn't here becomes a stand-in QR code, and a fix-up clip that isn't here is dropped from the overlays.
"""
from __future__ import annotations

import json
import os
import shutil
import tarfile
from pathlib import Path
from typing import Any, Callable

STAND_IN = "https://example.com"


def newest_bundle(show: Path) -> Path:
    found = list((show / "debug").glob("*.tar.gz"))
    if not found:
        raise FileNotFoundError(f"{show.name}: no debug bundle")
    return max(found, key=lambda p: int(p.name[:-len(".tar.gz")].rsplit("-", 1)[1], 36))


def relocate(value: Any, moves: list[tuple[str, str]]) -> Any:
    """Every string in a JSON value with the first matching path prefix swapped."""
    if isinstance(value, dict):
        return {k: relocate(v, moves) for k, v in value.items()}
    if isinstance(value, list):
        return [relocate(v, moves) for v in value]
    if isinstance(value, str):
        for old, new in moves:
            if value == old or value.startswith(old + "/"):
                return new + value[len(old):]
    return value


def without_missing_media(edl: dict[str, Any], stand_in: Callable[[Path], Any]) -> dict[str, Any]:
    segments = []
    for seg in edl["segments"]:
        image = (seg.get("card") or {}).get("image")
        if image and "{PACKAGE}" not in image and not Path(image).is_file():
            stand_in(Path(image))
        segments.append(seg)
    overlays = [o for o in edl.get("overlays", [])
                if not o.get("file") or "{PACKAGE}" in o["file"] or Path(o["file"]).is_file()]
    return {**edl, "segments": segments, "overlays": overlays}


def _link(target: Path, link: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target.resolve())


def rebuild(show: Path, out: Path, package: Path, stand_in: Callable[[Path], Any]) -> Path:
    """Write the replay job for one corpus show and return its folder (an earlier one is replaced)."""
    show, job, package = show.resolve(), out.resolve() / show.name, package.resolve()
    if job.is_symlink():
        raise ValueError(f"{job} is a link: rebuilding there would delete what it points at")
    if job == show or job in show.parents or show in job.parents:
        raise ValueError(f"--out {out} is the corpus itself: rebuilding there would delete the show's recordings")
    if job == package or job in package.parents or package in job.parents:
        raise ValueError(f"--out {out} overlaps the package: rebuilding there would delete it")
    bundled = newest_bundle(show)
    with tarfile.open(bundled) as t:
        if not {"brief.json", "show/edl.json"} <= set(t.getnames()):
            raise FileNotFoundError(f"{bundled.name} has no brief.json or show/edl.json: that run never made an edit")
    if job.exists():
        shutil.rmtree(job)
    (job / "show").mkdir(parents=True)
    (job / "out").mkdir()
    with tarfile.open(bundled) as t:
        files = {n: json.loads(t.extractfile(n).read()) for n in t.getnames()
                 if n.endswith(".json") and (n == "brief.json" or n.startswith("show/"))
                 and "/check/" not in n and "layout" not in n}
    brief = files["brief.json"]
    moves = [(str(Path(brief["showDir"]).parent), str(job)), (brief["packageDir"], str(package))]
    claim = json.loads((show / "bench" / "claim.json").read_text())
    used = [s for s in claim["brief"]["sources"] if s.get("role") != "ignore"]       # as the editor numbers its downloads
    for i, src in enumerate(used, 1):
        name = os.path.basename(src["path"])
        _link(show / "recordings" / name, job / "src" / f"{i:02d}{Path(name).suffix.lower()}")
    for p in sorted((show / "packages").glob("*")):
        _link(p, job / "packages" / p.name)
    for name, value in files.items():
        value = relocate(value, moves)
        if name == "show/edl.json":
            value = without_missing_media({**value, "package": str(package)}, stand_in)
        path = job / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=1))
    return job
