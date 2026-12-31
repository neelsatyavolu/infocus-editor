"""Score the benchmark runs: airable, quality (0-100), wall time and API-price cost.

    uv run python experiments/model-bench/score.py <bench_dir> [<claude_config_dir>]

Optional <bench_dir>/grades.json holds the morning read of the rendered cards: {"<run>": {"<segment id>": "off"}}.
An "off" card scores 0. Writes <bench_dir>/results.csv and prints a ranked table.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

FIXTURE = Path("~/InFocusEditor/fixtures/2026-10-21").expanduser()
FRAME_SLACK, ZERO_AT = 15, 180  # full marks within 15 frames, none at 3 s (59.94 fps)
PEAK_DBFS, PEAK_TOL = -6.0, 0.3
BASELINE = "gpt-6.1-sol-low"

# Standard API prices, USD per 1M tokens, checked 2026-11-17 (developers.openai.com/api/docs/pricing,
# platform.claude.com/docs/en/about-claude/pricing, anthropic.com/claude-haiku-5-5).
OPENAI = {  # input, cached, cache_write, output; long = over 272K input, whole request
    "gpt-6.1-sol": {"short": (2.00, 0.10, 2.50, 10.00), "long": (4.00, 0.20, 5.00, 15.00)},
    "gpt-6.2-sol": {"short": (2.00, 0.10, 2.50, 10.00), "long": (4.00, 0.20, 5.00, 15.00)},
    "gpt-6-luna": {"short": (0.10, 0.01, 0.125, 0.50), "long": (0.20, 0.02, 0.25, 0.75)},
}
OPENAI_LONG = 272_000
CLAUDE = {  # input, 5m write, 1h write, cache read, output; Haiku's "long" = prompt over 100K, whole request
    "claude-sonnet-5-5": {"short": (2.00, 2.50, 4.00, 0.10, 10.00), "long": None},
    "claude-haiku-5-5": {"short": (0.10, 0.125, 0.20, 0.01, 0.50), "long": (0.50, 0.625, 1.00, 0.05, 2.50)},
}
HAIKU_LONG = 100_000


# ---------- cost ----------

def _n(d: dict, key: str) -> int:
    v = d.get(key)
    return v if isinstance(v, int) and v > 0 else 0


def openai_request_cost(model: str, usage: dict) -> float:
    inp, cached, write = _n(usage, "input_tokens"), _n(usage, "cached_input_tokens"), \
        _n(usage, "cache_write_input_tokens")
    p_in, p_cached, p_write, p_out = OPENAI[model]["long" if inp > OPENAI_LONG else "short"]
    fresh = max(inp - cached - write, 0)
    return (fresh * p_in + cached * p_cached + write * p_write + _n(usage, "output_tokens") * p_out) / 1e6


def claude_request_cost(model: str, usage: dict) -> float:
    inp, read = _n(usage, "input_tokens"), _n(usage, "cache_read_input_tokens")
    split = usage.get("cache_creation") or {}
    w1h = _n(split, "ephemeral_1h_input_tokens")
    w5m = _n(split, "ephemeral_5m_input_tokens") or max(_n(usage, "cache_creation_input_tokens") - w1h, 0)
    prices = CLAUDE[model]
    tier = prices["long"] if prices["long"] and inp + read + w5m + w1h > HAIKU_LONG else prices["short"]
    p_in, p_5m, p_1h, p_read, p_out = tier
    return (inp * p_in + w5m * p_5m + w1h * p_1h + read * p_read + _n(usage, "output_tokens") * p_out) / 1e6


def codex_cost(run: Path, model: str) -> tuple[float, int]:
    cost, seen = 0.0, set()
    for path in sorted((run / "data" / "codex-home" / "sessions").rglob("*.jsonl")):
        for i, line in enumerate(path.read_text().splitlines()):
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            p = e.get("payload")
            if e.get("type") != "token_usage_record" or not isinstance(p, dict) or not isinstance(p.get("usage"), dict):
                continue
            key = p.get("response_id") or f"{path}:{i}"
            if key not in seen:
                seen.add(key)
                cost += openai_request_cost(model, p["usage"])
    return cost, len(seen)


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def claude_cost(claude_config: Path, model: str, start: float, end: float) -> tuple[float, int]:
    """Per-request usage from the CLI's session files for the bench worktree, inside this run's time window."""
    usage_by_id: dict[str, tuple[str, dict]] = {}
    for proj in (claude_config / "projects").glob("*4b95d417*scratchpad-repo"):
        for path in proj.rglob("*.jsonl"):
            if path.stat().st_mtime < start:
                continue
            for line in path.read_text().splitlines():
                try:
                    e = json.loads(line)
                except json.JSONDecodeError:
                    continue
                msg = e.get("message") if isinstance(e.get("message"), dict) else {}
                if e.get("type") != "assistant" or not isinstance(msg.get("usage"), dict) or not e.get("timestamp"):
                    continue
                if not start <= _ts(e["timestamp"]) <= end:
                    continue
                usage_by_id[msg.get("id") or e.get("uuid")] = (msg.get("model") or model, msg["usage"])
    cost = sum(claude_request_cost(m if m in CLAUDE else model, u) for m, u in usage_by_id.values())
    return cost, len(usage_by_id)


# ---------- quality ----------

FACT_RE = re.compile(
    r"https?://\S+|\b[\w.-]+\.(?:com|org|net|io|ly|gg|me)/\S*|\b\d{1,2}:\d{2}\b|\b\d+(?:st|nd|rd|th)?\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b|"
    r"\b(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*day\b", re.IGNORECASE)


def facts(text: str) -> set[str]:
    out = set()
    for m in FACT_RE.findall(text.lower()):
        m = re.sub(r"(st|nd|rd|th)$", "", m) if re.fullmatch(r"\d+(st|nd|rd|th)", m) else m
        out.add(m[:3] if m.isalpha() else m.rstrip(".,;"))
    return out


def card_text(card: dict | None) -> str:
    if not card:
        return ""
    return " ; ".join([str(card.get("title") or "")] + [str(p) for p in card.get("points") or []])


def card_score(card: dict | None, announcement: str) -> tuple[float, str]:
    if not card or not card.get("title") or not card.get("points"):
        return 0.0, "missing"
    want, got = facts(announcement), facts(card_text(card))
    kept = len(want & got) / len(want) if want else 1.0
    invented = got - want
    readable = all(str(p).strip() and len(str(p)) <= 60 for p in card["points"])
    score = 0.5 * kept + 0.3 * (not invented) + 0.2 * readable
    note = [] if kept == 1 else [f"dropped {sorted(want - got)}"]
    note += [f"invented {sorted(invented)}"] if invented else []
    note += [] if readable else ["empty or long point"]
    return score, "; ".join(note)


def frame_score(d: int) -> float:
    return 1.0 if d <= FRAME_SLACK else max(0.0, 1 - (d - FRAME_SLACK) / (ZERO_AT - FRAME_SLACK))


def score_run(run: Path, expected: dict, claim: dict, grades: dict) -> dict[str, Any]:
    res = json.loads((run / "result.json").read_text())
    row: dict[str, Any] = {"run": run.name, "backend": res.get("backend"), "model": res.get("model"),
                           "effort": res.get("effort"), "status": res.get("status"),
                           "minutes": round((res.get("elapsed_s") or 0) / 60, 1)}
    shows = sorted((run / "jobs").glob("*/show")) if (run / "jobs").exists() else []
    show = shows[-1] if shows else None
    edl_path = show / "edl.json" if show else None
    problems: list[str] = []
    if res.get("status") != "REVIEW":
        problems.append(f"status {res.get('status')}: {(res.get('failed') or res.get('message') or '')[:160]}")
    edl = json.loads(edl_path.read_text()) if edl_path and edl_path.exists() else None
    if edl is None:
        problems.append("no edl.json")
        row.update(airable=False, problems=" | ".join(problems), quality=0)
        return row

    segs, want = edl.get("segments", []), expected["segments"]
    if [s.get("kind") for s in segs] != [s.get("kind") for s in want]:
        problems.append("segment kinds/order differ")
    if not segs or "Intro" not in segs[0].get("path", "") or "Outro" not in segs[-1].get("path", ""):
        problems.append("intro/outro not first/last")
    got_src = [s for s in segs if s.get("kind") == "source"]
    want_src = [s for s in want if s.get("kind") == "source"]
    if any(g.get("in", 0) < expected["intro_end"] or g.get("out", 0) > expected["outro_start"] for g in got_src):
        problems.append("a segment crosses the old intro/outro")
    verify_path = show / "check" / "verify.json"
    verify = json.loads(verify_path.read_text()) if verify_path.exists() else {}
    if not verify.get("pass"):
        problems.append(f"verify: {str(verify.get('failures', 'missing'))[:160]}")
    if any(abs(r.get("peak", 0) - PEAK_DBFS) > PEAK_TOL for r in verify.get("loudness", []) if r.get("peak") is not None):
        problems.append("anchor peaks off -6 dBFS")
    completed = res.get("completed") or {}
    if (completed.get("checks") or {}).get("coversClean") is not True:
        problems.append("covers not clean")

    # cuts (40)
    devs = [abs(g.get(k, 0) - w[k]) for g, w in zip(got_src, want_src) for k in ("in", "out")]
    cuts = 40 * (sum(map(frame_score, devs)) / len(devs) if devs and len(got_src) == len(want_src) else 0)
    # cards (40): judged against the announcement, not the approved wording
    announcements = {a.split(":")[0].strip().lower(): a for a in claim["brief"]["announcements"]}
    by_id = {s.get("id"): s for s in got_src}
    card_rows, notes = [], []
    for i, w in enumerate(want_src):
        if not w.get("card"):
            continue
        g = by_id.get(w["id"]) or (got_src[i] if i < len(got_src) else {})
        ann = announcements.get(w["card"]["title"].lower(), "")
        s, note = card_score(g.get("card"), ann)
        if (grades.get(run.name) or {}).get(w["id"]) == "off":
            s, note = 0.0, "graded off; " + note
        card_rows.append(s)
        if note:
            notes.append(f"{w['id']}: {note}")
    cards = 40 * (sum(card_rows) / len(card_rows) if card_rows else 0)
    # covers and names (10)
    anchors = set(claim["brief"].get("anchors") or [])
    names = [(o.get("render") or {}).get(k) for o in edl.get("overlays", []) for k in ("name1", "name2", "name")]
    names = [n for n in names if n]
    covers = 5 * (len(edl.get("overlays", [])) >= len(expected["overlays"])) + \
        5 * (sum(n in anchors for n in names) / len(names) if names else 0)
    # self-flags (10)
    flagged = sum(1 for d in completed.get("decisions") or [] if d.get("flagged"))
    flags = 0 if completed.get("needsReview") and not flagged else max(0, 10 - 2 * flagged)
    flags = flags if not completed.get("needsReview") else min(flags, 6)

    row.update(airable=not problems, quality=round(cuts + cards + covers + flags, 1), cuts=round(cuts, 1),
               cards=round(cards, 1), covers=round(covers, 1), flags=flags,
               worst_cut_frames=max(devs) if devs else None,
               mean_cut_frames=round(sum(devs) / len(devs), 1) if devs else None,
               problems=" | ".join(problems), card_notes=" | ".join(notes))
    return row


def main() -> None:
    bench = Path(sys.argv[1])
    claude_config = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    expected = json.loads((FIXTURE / "golden" / "expected.json").read_text())
    claim = json.loads((FIXTURE / "golden" / "claim.json").read_text())
    grades_path = bench / "grades.json"
    grades = json.loads(grades_path.read_text()) if grades_path.exists() else {}
    rows = []
    for run in sorted((bench / "runs").iterdir()):
        if not (run / "result.json").exists():
            continue
        row = score_run(run, expected, claim, grades)
        res = json.loads((run / "result.json").read_text())
        start = res.get("started") or 0
        if row["backend"] == "codex":
            cost, reqs = codex_cost(run, row["model"])
        elif claude_config:
            cost, reqs = claude_cost(claude_config, row["model"], start, start + (res.get("elapsed_s") or 0))
        else:
            cost, reqs = float("nan"), 0
        row.update(cost_usd=round(cost, 4), requests=reqs)
        rows.append(row)
    base = next((r for r in rows if r["run"] == BASELINE), None)
    for r in rows:
        r["quality_vs_baseline"] = round(r["quality"] - base["quality"], 1) if base else None
    rows.sort(key=lambda r: (not r["airable"], r["cost_usd"], r["minutes"]))
    cols = ["run", "airable", "quality", "quality_vs_baseline", "cost_usd", "minutes", "cuts", "cards", "covers",
            "flags", "mean_cut_frames", "worst_cut_frames", "requests", "status", "problems", "card_notes",
            "backend", "model", "effort"]
    with (bench / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(f"{r['run']:<26} {'AIR' if r['airable'] else '---'} q={r['quality']:<5} "
              f"${r['cost_usd']:<7} {r['minutes']:>5} min  {r.get('problems') or ''}"[:200])


if __name__ == "__main__":
    main()
