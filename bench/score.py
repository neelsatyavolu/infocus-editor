"""Score one run against its show's answer key: airable, quality out of 100, time and API-equivalent cost.

The rules are the November bench's (experiments/model-bench/score.py), generalised from 10-21 to every show:
- **airable**: the run reached review, wrote an edit list, kept intro first and outro last, used nothing from before
  the old intro or after the old outro, passed verify (peaks at -6 dBFS) and left covers clean.
- **cuts (40)**: takes are compared after merging back-to-back segments (a cut between them is invisible) and ones split by a pause of
  at most 2 s with no transcript line in it (trimming a pause is pacing, not a different take). Each key
  take is paired with the run take of the same recording that overlaps it most. Full marks within the key's
  `cut_tolerance_frames`, none at 180 frames. Unpaired takes on either side score 0.
- **cards (40)**: each announcement in the claim against the run's best card for it (facts kept, none invented,
  short points).
- **covers and names (10)**: names on name bars must be anchors (first or full name). When the key lists overlays,
  half the marks are for having at least as many.
- **self-flags (10)**: as in November.

A run dir (`<run>/jobs/<job>/show`, `<run>/result.json`) and an extracted debug bundle (`<bundle>/show`,
`<bundle>/result.json` holding the completed result) are both read.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from bench import prices, timings

ZERO_AT = 180
PEAK_DBFS, PEAK_TOL = -6.0, 0.3

MIN_NICKNAME = 3
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
FACT_RE = re.compile(r"""
    (?P<link>(?:https?://)?(?:www\.)?[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|ly|gg|me|edu|us)(?:/[^\s),;]*)?)
  | (?<![\w./])(?P<md>\d{1,2})/(?P<mdd>\d{1,2})(?![\w/])
  | (?P<time>\d{1,2}(?::\d{2})?)\s*(?:a\.?m\b\.?|p\.?m\b\.?)
  | \b(?P<clock>\d{1,2}:\d{2})\b
  | \b(?P<num>\d+)(?:st|nd|rd|th)?\b
  | \b(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?
        |oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b
  | \b(?P<day>mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?
        |sun(?:day)?)\b
""", re.IGNORECASE | re.VERBOSE)


def _clock(t: str) -> str:
    return t[:-3] if t.endswith(":00") else t


def facts(text: str) -> set[str]:
    """Dates, times, days, numbers and links in a card or an announcement, in one spelling each."""
    text = re.sub(r"(?<=\w) slash (?=\w)", "/", text.lower())
    text = re.sub(r"(?<=\w) dot (?=\w)", ".", text)
    out: set[str] = set()
    for m in FACT_RE.finditer(text):
        if m["link"]:
            out.add(re.sub(r"^(?:https?://)?(?:www\.)?", "", m["link"]).rstrip(".,;/)"))
        elif m["md"]:
            if 1 <= int(m["md"]) <= 12:
                out |= {MONTHS[int(m["md"]) - 1], str(int(m["mdd"]))}
        elif m["time"] or m["clock"]:
            out.add(_clock(m["time"] or m["clock"]))
        elif m["num"]:
            out.add(str(int(m["num"])) if len(m["num"]) < 4 else m["num"])
        else:
            out.add((m["month"] or m["day"])[:3])
    return out


def date_facts(show: str) -> set[str]:
    """Facts a card may state for "today" and "tomorrow": the show date and the day after."""
    m = re.search(r"(\d{2})-(\d{2})-(\d{4})", show)
    if not m:
        return set()
    day = date(int(m[3]), int(m[1]), int(m[2]))
    return set().union(*(facts(d.strftime("%B %d %A").replace(" 0", " ")) for d in (day, day + timedelta(days=1))))


def card_score(card: dict | None, announcement: str, known: set[str] = frozenset()) -> float:
    if not card or not card.get("title") or not card.get("points"):
        return 0.0
    want = facts(announcement)
    got = facts(" ; ".join([str(card.get("title") or "")] + [str(p) for p in card.get("points") or []]))
    kept = len(want & got) / len(want) if want else 1.0
    readable = all(str(p).strip() and len(str(p)) <= 60 for p in card["points"])
    return 0.5 * kept + 0.3 * (not (got - want - known)) + 0.2 * readable


def frame_score(d: int, slack: int) -> float:
    return 1.0 if d <= slack else max(0.0, 1 - (d - slack) / (ZERO_AT - slack))


def _job_dir(run: Path) -> Path:
    jobs = sorted((run / "jobs").glob("*/show")) if (run / "jobs").is_dir() else []
    return jobs[-1].parent if jobs else run


def _read(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text()) if path.is_file() else None


Quiet = Callable[[str | None, int, int], bool]
MAX_JOIN_S = 2.0


def _fps(fps: str | float) -> float:
    return float(Fraction(fps)) if isinstance(fps, str) else float(fps)


def quiet_gaps(speech: dict[str, list[tuple[float, float]]], fps: str | float) -> Quiet:
    """Whether frames a..b of a recording are a short pause: at most MAX_JOIN_S, with no transcript line in it."""
    rate = _fps(fps)

    only = next(iter(speech.values())) if len(speech) == 1 else None

    def quiet(rec: str | None, a: int, b: int) -> bool:
        spans = speech.get(rec) if rec is not None else only     # a hand key's takes name no recording
        if not spans or not 0 < b - a <= MAX_JOIN_S * rate:
            return False
        return not any(s < b / rate and e > a / rate for s, e in spans)
    return quiet


def read_speech(job: Path, mapping: dict[str, str]) -> dict[str, list[tuple[float, float]]]:
    """Transcript line spans in seconds from the run's analysis, keyed by the key's recording ids."""
    out: dict[str, list[tuple[float, float]]] = {}
    for run_id, key_id in mapping.items():
        path = job / "show" / "analysis" / run_id / "transcript.txt"
        if path.is_file():
            out[key_id] = [(float(p[0]), float(p[1])) for p in (ln.split() for ln in path.read_text().splitlines())
                           if len(p) >= 2 and _number(p[0]) and _number(p[1])]
    return out


def _number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


def takes(segments: list[dict], quiet: Quiet | None = None) -> list[dict]:
    """Source segments in aired order. Back-to-back ones (same recording, out == next in) are merged, and
    with quiet given so are ones split only by a short pause, which is a pacing choice, not a different take."""
    out: list[dict] = []
    for s in segments:
        if s.get("kind") != "source":
            continue
        last = out[-1] if out else None
        if last and last["recording"] == s.get("recording") and (
                last["out"] == s.get("in") or (quiet is not None and quiet(last["recording"], last["out"], s.get("in", 0)))):
            out[-1] = {**out[-1], "out": s["out"]}
        else:
            out.append({"recording": s.get("recording"), "in": s.get("in", 0), "out": s.get("out", 0)})
    return out


def cut_score(got: list[dict], want: list[dict], slack: int) -> tuple[float, list[int]]:
    """Share of full marks, and the frame deviations of paired takes."""
    used: set[int] = set()
    total, devs = 0.0, []
    for w in want:
        best, overlap = None, 0
        for i, g in enumerate(got):
            same = w["recording"] is None or g["recording"] == w["recording"]
            o = min(g["out"], w["out"]) - max(g["in"], w["in"])
            if i not in used and same and o > overlap:
                best, overlap = i, o
        if best is None:
            continue
        used.add(best)
        d_in, d_out = abs(got[best]["in"] - w["in"]), abs(got[best]["out"] - w["out"])
        devs += [d_in, d_out]
        total += (frame_score(d_in, slack) + frame_score(d_out, slack)) / 2
    denom = max(len(want), len(got))
    return (total / denom if denom else 0.0), devs


def _files(recordings: list[dict]) -> dict[str, tuple[str, ...]]:
    """Each recording's files. Cameras are listed in any order (it follows their labels, which a run may correct);
    the parts of a joined recording play in the order given."""
    out = {}
    for r in (r for r in recordings if "id" in r):
        names = [Path(f["path"]).name for f in r.get("files", [])]
        out[r["id"]] = tuple(sorted(names) if r.get("kind") == "multicam" else names)
    return out


def recording_map(run_recordings: list[dict], key_recordings: list[dict]) -> dict[str, str]:
    """Run recording id -> key recording id, by the files (src/NN.mov, in download order) each was built from.
    Ids are assigned per job, so the same files can be r1 in one run and r2 in another. Files joined in another
    order are another recording. A run recording the key doesn't have gets an id no key recording uses."""
    if not key_recordings:                  # hand keys don't list recordings: their ids are r1.. in file order
        return {rid: rid for rid in _files(run_recordings)}
    by_files = {files: rid for rid, files in _files(key_recordings).items()}
    return {rid: by_files.get(files, f"unmatched:{rid}") for rid, files in _files(run_recordings).items()}


def _renamed(edl: dict, mapping: dict[str, str]) -> dict:
    segs = [{**s, "recording": mapping.get(s["recording"], s["recording"])} if s.get("kind") == "source" else s
            for s in edl.get("segments", [])]
    return {**edl, "segments": segs}


def _is_anchor(name: str, anchors: list[str]) -> bool:
    """Full name, first name, or a nickname of 3+ letters the first name starts with (Ceci for Cecilia)."""
    first = name.split(" ")[0]
    return any(name == a or name.startswith(a + " ") or (len(a) >= MIN_NICKNAME and first.startswith(a))
               for a in anchors)


def _problems(res: dict, status: str, edl: dict, key: dict, verify: dict, completed: dict) -> list[str]:
    out = []
    if status != "REVIEW":
        out.append(f"status {status}: {str(res.get('failed') or res.get('message') or '')[:160]}")
    segs = edl.get("segments", [])
    if not segs or "Intro" not in str(segs[0].get("path", "")) or "Outro" not in str(segs[-1].get("path", "")):
        out.append("intro/outro not first/last")
    first, last = key.get("intro_recording"), key.get("outro_recording")
    slack = key["cut_tolerance_frames"]  # the key's bounds are only known to within its own tolerance
    for s in (s for s in segs if s.get("kind") == "source"):
        if (first is None or s.get("recording") == first) and s.get("in", 0) < key["intro_end"] - slack or \
                (last is None or s.get("recording") == last) and s.get("out", 0) > key["outro_start"] + slack:
            out.append("a segment crosses the old intro/outro")
            break
    if not verify.get("pass"):
        out.append(f"verify: {str(verify.get('failures', 'missing'))[:160]}")
    if any(abs(r["peak"] - PEAK_DBFS) > PEAK_TOL for r in verify.get("loudness", []) if r.get("peak") is not None):
        out.append("anchor peaks off -6 dBFS")
    if (completed.get("checks") or {}).get("coversClean") is not True:
        out.append("covers not clean")
    return out


def _cards(edl: dict, announcements: list[str], known: set[str] = frozenset()) -> float:
    if not announcements:
        return 1.0
    cards = [s["card"] for s in edl.get("segments", []) if isinstance(s.get("card"), dict)]
    return sum(max((card_score(c, a, known) for c in cards), default=0.0) for a in announcements) / len(announcements)


def _covers(edl: dict, key: dict, anchors: list[str]) -> float:
    names = [(o.get("render") or {}).get(k) for o in edl.get("overlays", []) for k in ("name1", "name2", "name")]
    names = [n for n in names if n]
    named = sum(_is_anchor(n, anchors) for n in names) / len(names) if names else 0.0
    if key.get("overlays"):
        return 5 * (len(edl.get("overlays", [])) >= len(key["overlays"])) + 5 * named
    return 10 * named


def _flags(completed: dict) -> int:
    flagged = sum(1 for d in completed.get("decisions") or [] if d.get("flagged"))
    flags = 0 if completed.get("needsReview") and not flagged else max(0, 10 - 2 * flagged)
    return flags if not completed.get("needsReview") else min(flags, 6)


def _cost(run: Path, job: Path) -> tuple[float | None, int]:
    home = run / "data" / "codex-home"
    if (home / "sessions").is_dir():
        return prices.codex_sessions_cost(home)
    agents = "\n".join(p.read_text(errors="replace") for p in sorted((job / "logs").glob("agent-*-codex.jsonl")))
    usage = timings.turn_usage(agents)
    return (prices.turn_totals_cost(usage), usage["agent_turns"]) if usage["agent_turns"] else (None, 0)


def score_run(run: Path, key: dict, claim: dict) -> dict[str, Any]:
    job = _job_dir(run)
    res = _read(run / "result.json") or _read(job / "result.json") or {}
    completed = res.get("completed") or (res if "checks" in res else {})
    status = str(res.get("status") or ("REVIEW" if "checks" in res else "MISSING"))
    log = job / "logs" / "editor.log"
    found = timings.last_run(timings.stages(log.read_text(errors="replace"))) if log.is_file() else []
    cost, requests = _cost(run, job)
    row: dict[str, Any] = {
        "status": status,
        "minutes": round((res.get("elapsed_s") or sum(s.seconds for s in found)) / 60, 1),
        "stage_minutes": {s.name: round(s.seconds / 60, 1) for s in found},
        "cost_usd": None if cost is None else round(cost, 2), "agent_requests": requests,
        "notes": "key unverified" if key.get("verified") is False else ""}
    edl = _read(job / "show" / "edl.json")
    if edl is None:
        return {**row, "airable": False, "quality": 0, "cuts": 0, "cards": 0, "covers": 0, "flags": 0,
                "problems": " | ".join(([] if status == "REVIEW" else [f"status {status}"]) + ["no edl.json"])}
    run_recs = (_read(job / "show" / "recordings.json") or {}).get("recordings") or []
    mapping = recording_map(run_recs, key.get("recordings") or [])
    edl = _renamed(edl, mapping)
    if any(v.startswith("unmatched:") for v in mapping.values()):
        row = {**row, "notes": "; ".join(filter(None, [row["notes"], "a run recording isn't in the key"]))}
    quiet = quiet_gaps(read_speech(job, mapping), key.get("fps") or 30)
    verify = _read(job / "show" / "check" / "verify.json") or {}
    problems = _problems(res, status, edl, key, verify, completed)
    share, devs = cut_score(takes(edl.get("segments", []), quiet), takes(key["segments"], quiet),
                            key["cut_tolerance_frames"])
    brief = claim.get("brief") or {}
    cuts, cards = 40 * share, 40 * _cards(edl, list(brief.get("announcements") or []),
                                         date_facts(str(key.get("show") or "")))
    covers, flags = _covers(edl, key, list(brief.get("anchors") or [])), _flags(completed)
    return {**row, "airable": not problems, "quality": round(cuts + cards + covers + flags, 1),
            "cuts": round(cuts, 1), "cards": round(cards, 1), "covers": round(covers, 1), "flags": flags,
            "worst_cut_frames": max(devs) if devs else None,
            "mean_cut_frames": round(sum(devs) / len(devs), 1) if devs else None, "problems": " | ".join(problems)}
