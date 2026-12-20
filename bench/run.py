"""Run the real editor on corpus shows, one process per run, within the break's run budget.

A run lives in `<runs>/<set>/<show>-<setup>-<n>/`. A run dir with `result.json` is done; it's planned again only
with `retry` when its status isn't REVIEW. Every started run is counted in the ledger before it starts.
"""
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from bench import ledger

SETUPS = {"sol-low": ("gpt-6.2-sol", "low"), "sol-medium": ("gpt-6.2-sol", "medium")}
BUDGET, HARD_STOP = 110, 130
TIMEOUT_S = 90 * 60  # the editor's own limit is 75 minutes
OK = "REVIEW"


class BudgetError(Exception):
    pass


@dataclass(frozen=True)
class RunSpec:
    show: Path
    setup: str
    n: int
    dir: Path


def _status(run_dir: Path) -> str | None:
    path = run_dir / "result.json"
    if not path.exists():
        return None
    try:
        return str(json.loads(path.read_text()).get("status"))
    except (json.JSONDecodeError, OSError):
        return "UNREADABLE"


def plan(shows: list[Path], setups: list[str], repeat: int, runs_dir: Path, retry: bool = False) -> list[RunSpec]:
    unknown = [s for s in setups if s not in SETUPS]
    if unknown:
        raise ValueError(f"unknown setup {', '.join(unknown)}; choose from {', '.join(SETUPS)}")
    out = []
    for show in shows:
        for setup in setups:
            for n in range(1, repeat + 1):
                spec = RunSpec(show, setup, n, runs_dir / f"{show.name}-{setup}-{n}")
                status = _status(spec.dir)
                if status is None or (retry and status != OK):
                    out.append(spec)
    return out


def subprocess_starter(spec: RunSpec, timeout_s: float) -> None:
    spec.dir.mkdir(parents=True, exist_ok=True)
    with (spec.dir / "stdout.log").open("w") as log:
        subprocess.run([sys.executable, "-m", "bench.run_one", str(spec.show / "bench" / "claim.json"), spec.setup,
                        str(spec.dir)], stdout=log, stderr=subprocess.STDOUT, timeout=timeout_s, check=False)


def _record(spec: RunSpec, status: str, message: str) -> None:
    spec.dir.mkdir(parents=True, exist_ok=True)
    model, effort = SETUPS[spec.setup]
    (spec.dir / "result.json").write_text(json.dumps(
        {"backend": "codex", "model": model, "effort": effort, "status": status, "message": message}, indent=2))


def check_budget(started: int, over_budget: bool) -> None:
    if started >= HARD_STOP:
        raise BudgetError(f"{started} runs started; the hard stop is {HARD_STOP}")
    if started >= BUDGET and not over_budget:
        raise BudgetError(f"{started} runs started; the budget is {BUDGET} (ask, then pass --over-budget)")


def execute(specs: list[RunSpec], ledger_csv: Path, starter: Callable[[RunSpec, float], None] = subprocess_starter,
            over_budget: bool = False, timeout_s: float = TIMEOUT_S) -> None:
    for spec in specs:
        check_budget(ledger.count(ledger_csv), over_budget)
        total = ledger.start(ledger_csv, spec)
        result = spec.dir / "result.json"
        if result.exists():
            result.unlink()  # a retry: the earlier result is replaced
        print(f"run {total}: {spec.show.name} {spec.setup} #{spec.n}", flush=True)
        try:
            starter(spec, timeout_s)
        except subprocess.TimeoutExpired:
            _record(spec, "TIMEOUT", f"no result after {timeout_s / 60:.0f} minutes")
            continue
        if not result.exists():
            _record(spec, "CRASHED", "the run ended without writing result.json")
