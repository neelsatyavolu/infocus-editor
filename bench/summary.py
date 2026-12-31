"""`<corpus>/SUMMARY.md`: what the semester looked like, for writing plan 2. Held-out shows appear by date only."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from statistics import median


def _rows(path: Path) -> list[dict]:
    return list(csv.DictReader(path.open())) if path.exists() else []


def _key_line(show: Path) -> str:
    path = show / "golden" / "expected.json"
    if not path.exists():
        return f"| {show.name} | no key | | |"
    key = json.loads(path.read_text())
    takes = sum(1 for s in key["segments"] if s.get("kind") == "source")
    conf = key.get("min_confidence")
    return f"| {show.name} | {key['origin']} | {takes} | {'' if conf is None else f'{conf:.2f}'} |"


def _stage_table(rows: list[dict]) -> list[str]:
    stages = [c[:-2] for c in (rows[0].keys() if rows else []) if c.endswith("_s") and c != "total_s"] + ["total"]
    out = ["| Stage | Median min | Max min | Runs |", "|---|---|---|---|"]
    for stage in stages:
        mins = [float(r[f"{stage}_s"]) / 60 for r in rows if r.get(f"{stage}_s")]
        if mins:
            out.append(f"| {stage} | {median(mins):.1f} | {max(mins):.1f} | {len(mins)} |")
    return out


def _timings(corpus: Path) -> list[str]:
    rows = _rows(corpus / "timings.csv")
    if not rows:
        return []
    return ["", "## Time per stage (studio Mac, every semester run)", "", "First edits:", "",
            *_stage_table([r for r in rows if r["kind"] == "edit"]), "", "Fix runs:", "",
            *_stage_table([r for r in rows if r["kind"] == "fix"])]


def render(corpus: Path) -> str:
    split = json.loads((corpus / "split.json").read_text())
    held = set(split["held_out"])
    inv = _rows(corpus / "inventory.csv")
    fb = [r for r in _rows(corpus / "feedback.csv") if r["date"] not in held]
    lines = ["# Semester corpus summary", "",
             f"{len(inv)} aired shows. Held out (not looked at until the final check): "
             f"{', '.join(sorted(held)) or 'none'}. Dev: {', '.join(split['dev'])}. Rest: {', '.join(split['rest'])}.",
             "", "## Shows", "", "| Show | Aired from | Fix rounds | Cost (API $) | Run minutes |", "|---|---|---|---|---|"]
    for r in inv:
        if r["date"] in held:
            lines.append(f"| {r['date']} | held out | | | |")
        else:
            lines.append(f"| {r['date']} | {r['aired_from']} | {r['fix_rounds']} | {r['cost_usd']} | {r['run_minutes']} |")
    lines += ["", "## Producer feedback (held-out shows left out)", "", "| Show | Source | Kinds | What they said |",
              "|---|---|---|---|"]
    lines += [f"| {r['date']} | {r['source']} | {r['kinds']} | {r['text'][:160].replace('|', '/')} |" for r in fb]
    lines += ["", "## Answer keys", "", "| Show | Origin | Takes | Lowest confidence |", "|---|---|---|---|"]
    lines += [_key_line(corpus / r["date"]) for r in inv if r["date"] not in held]
    lines += _timings(corpus)
    return "\n".join(lines) + "\n"


def write(corpus: Path) -> Path:
    out = corpus / "SUMMARY.md"
    out.write_text(render(corpus))
    return out
