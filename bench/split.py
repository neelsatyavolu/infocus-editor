"""Which shows the winter work may look at (dev, rest) and which wait for the final check (held out).

Only shows the bench can re-run count: those with a brief (`golden/claim.json`). A quarter (rounded up) are
held out, with one of every recording kind that has two or more shows, drawn from shows producers said
nothing about (their feedback was read while building the corpus, so holding those out would hide nothing). Dev is 6 of the rest: every kind
present, then the shows producers said most about. The split is saved once and never silently changed.
"""
from __future__ import annotations

import json
import math
import random
import tarfile
from pathlib import Path

DEV_SIZE = 6
SEED = 20261220


class SplitError(Exception):
    pass


def _kind(show: Path) -> str:
    bundles = sorted((show / "debug").glob("*.tar.gz"))
    if not bundles:
        return "program"
    with tarfile.open(bundles[-1]) as t:
        edl = json.load(t.extractfile("show/edl.json"))
        data = json.load(t.extractfile("show/recordings.json"))
    recordings = data.get("recordings", []) if isinstance(data, dict) else data  # older bundles wrap the list
    if edl.get("recomposite"):
        return "green"
    return "multicam" if any(r.get("kind") == "multicam" for r in recordings) else "program"


def show_facts(corpus: Path) -> list[dict]:
    import csv
    sheet = corpus / "feedback.csv"
    rows = list(csv.DictReader(sheet.open())) if sheet.exists() else []
    out = []
    for show in sorted(p for p in corpus.iterdir() if (p / "golden" / "claim.json").exists()):
        out.append({"date": show.name, "kind": _kind(show),
                    "feedback": sum(1 for r in rows if r["date"] == show.name and r["source"] != "run error")})
    return out


def split(shows: list[dict], seed: int = SEED) -> dict[str, list[str]]:
    rng = random.Random(seed)
    by_kind: dict[str, list[dict]] = {}
    for s in shows:
        by_kind.setdefault(s["kind"], []).append(s)
    quiet = lambda group: [s for s in group if not s["feedback"]] or group  # noqa: E731
    held: list[str] = [rng.choice(quiet(group))["date"] for _, group in sorted(by_kind.items()) if len(group) >= 2]
    spare = [s for s in shows if s["date"] not in held and len(by_kind[s["kind"]]) >= 2]
    rng.shuffle(spare)
    spare.sort(key=lambda s: bool(s["feedback"]))  # shows producers said nothing about are held out first
    held += [s["date"] for s in spare][:max(0, math.ceil(len(shows) / 4) - len(held))]
    left = [s for s in shows if s["date"] not in held]
    ranked = sorted(left, key=lambda s: (-s["feedback"], s["date"]))
    dev = [next(s for s in ranked if s["kind"] == k)["date"] for k in sorted({s["kind"] for s in left})]
    dev += [s["date"] for s in ranked if s["date"] not in dev][:max(0, DEV_SIZE - len(dev))]
    rest = [s["date"] for s in left if s["date"] not in dev]
    return {"held_out": sorted(held), "dev": sorted(dev), "rest": sorted(rest)}


def save(result: dict[str, list[str]], path: Path, force: bool = False) -> None:
    if path.exists() and not force and json.loads(path.read_text()) != result:
        raise SplitError(f"{path} already holds a different split; pass --force to replace it")
    path.write_text(json.dumps(result, indent=1))
