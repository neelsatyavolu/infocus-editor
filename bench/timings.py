"""Where a job's minutes went, from its debug bundle: stage times from editor.log, tokens from the agent logs.

A stage starts at its `editor.progress: progress: <stage>:` line and ends at the next stage's line; the last one runs
to the log's final timestamp. A fix bundle's log also holds the job's earlier runs; only the last run is counted. Back-to-back lines of one stage merge. Log times carry no timezone; only differences
are used.
"""
from __future__ import annotations

import json
import re
import tarfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

STAGE_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) \S+\s+editor\.progress: progress: (\w+):")
TIME_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) ")
USAGE_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens")


@dataclass(frozen=True)
class Stage:
    name: str
    start: datetime
    seconds: float


def _when(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S.%f")


def stages(editor_log: str) -> list[Stage]:
    starts: list[tuple[str, datetime]] = []
    last: datetime | None = None
    for line in editor_log.splitlines():
        t = TIME_RE.match(line)
        if t:
            last = _when(t.group(1))
        m = STAGE_RE.match(line)
        if m and (not starts or starts[-1][0] != m.group(2)):
            starts.append((m.group(2), _when(m.group(1))))
    if not starts or last is None:
        return []
    ends = [s for _, s in starts[1:]] + [last]
    return [Stage(name, start, (end - start).total_seconds()) for (name, start), end in zip(starts, ends)]


def last_run(found: list[Stage]) -> list[Stage]:
    """A job's log holds every run of it (the first edit, then each fix); the last run starts after the last
    upload that has stages after it."""
    cut = max((i + 1 for i, s in enumerate(found[:-1]) if s.name == "upload"), default=0)
    return found[cut:]


def turn_usage(agent_jsonl: str) -> dict[str, int]:
    out = {"agent_turns": 0, **{k: 0 for k in USAGE_KEYS}}
    for line in agent_jsonl.splitlines():
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(e, dict) or e.get("type") != "turn.completed":
            continue
        out["agent_turns"] += 1
        usage = e.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        for k in USAGE_KEYS:
            v = usage.get(k)
            out[k] += v if isinstance(v, int) else 0
    return out


def _text(t: tarfile.TarFile, name: str) -> str:
    f = t.extractfile(name)
    return f.read().decode(errors="replace") if f else ""


def for_bundle(tar: Path) -> dict[str, Any]:
    with tarfile.open(tar) as t:
        names = t.getnames()
        log = _text(t, "logs/editor.log") if "logs/editor.log" in names else ""
        brief = json.loads(_text(t, "brief.json")) if "brief.json" in names else {}
        agents = "\n".join(_text(t, n) for n in names if re.fullmatch(r"logs/agent-\d+-\w+\.jsonl", n))
    found = last_run(stages(log))
    row: dict[str, Any] = {"bundle": tar.name, "version": brief.get("version"), "kind": brief.get("kind")}
    for s in found:
        row[f"{s.name}_s"] = row.get(f"{s.name}_s", 0.0) + s.seconds
    row["total_s"] = sum(s.seconds for s in found)
    row.update(turn_usage(agents))
    return row
