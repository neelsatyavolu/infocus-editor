"""Run-set reports and the ship gate.

Held-out shows appear with show, setup, airable and status only: no scores, problems or notes, even when a run
crashed, until the final check of the break.
"""
from __future__ import annotations

from statistics import mean
from typing import Any

MAX_DROP = 1.5
COLUMNS = ("show", "setup", "n", "airable", "status", "quality", "cuts", "cards", "covers", "flags", "minutes",
           "cost_usd", "problems", "notes")


def _cell(value: Any) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return "" if value is None else str(value).replace("|", "/")


def table(rows: list[dict[str, Any]], held_out: set[str]) -> str:
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for r in rows:
        shown = r if r["show"] not in held_out else {k: r.get(k) for k in ("show", "setup", "n", "airable", "status")}
        lines.append("| " + " | ".join(_cell(shown.get(c)) for c in COLUMNS) + " |")
    return "\n".join(lines)


def gate(baseline: dict[str, dict], candidate: dict[str, dict]) -> tuple[bool, list[str]]:
    """The spec's ship gate over the baseline's shows: (passes, reasons it doesn't)."""
    reasons = []
    for show, base in sorted(baseline.items()):
        cand = candidate.get(show)
        if cand is None:
            reasons.append(f"{show}: not run")
            continue
        if base.get("airable") and not cand.get("airable"):
            reasons.append(f"{show}: aired at baseline, not airable now ({cand.get('problems') or cand.get('status')})")
        drop = (base.get("quality") or 0) - (cand.get("quality") or 0)
        if drop > MAX_DROP:
            reasons.append(f"{show}: quality down {drop:.1f} points")
    common = [s for s in baseline if s in candidate]
    if common:
        b_q, c_q = (mean(d[s].get("quality") or 0 for s in common) for d in (baseline, candidate))
        faster = mean(candidate[s].get("minutes") or 0 for s in common) < mean(baseline[s].get("minutes") or 0 for s in common)
        cheaper = all(d[s].get("cost_usd") is not None for d in (baseline, candidate) for s in common) and \
            mean(candidate[s]["cost_usd"] for s in common) < mean(baseline[s]["cost_usd"] for s in common)
        if round(c_q, 1) < round(b_q, 1):
            reasons.append(f"mean quality down: {b_q:.1f} -> {c_q:.1f}")
        elif round(c_q, 1) == round(b_q, 1) and not (faster or cheaper):
            reasons.append(f"mean quality unchanged at {c_q:.1f}, and not faster or cheaper")
    return not reasons, reasons
