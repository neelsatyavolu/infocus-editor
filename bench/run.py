"""Run the real editor on corpus shows, one process per run, within the break's run budget.

A run lives in `<runs>/<set>/<show>-<setup>-<n>/`. A run dir with `result.json` is done; it's planned again only
with `retry` when its status isn't REVIEW. A dir with `started.json` and no result was interrupted (or another
process is running it) and is planned again only with `retry`. A retry moves the earlier attempt to
`<dir>.attempt-K` and starts in an empty dir. Every started run is counted in the ledger before it starts.
Retrying the same run from two processes at once isn't supported.
"""
from __future__ import annotations

import json
import os
import signal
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
STARTED = "started.json"


class BudgetError(Exception):
    pass


@dataclass(frozen=True)
class RunSpec:
    show: Path
    setup: str
    n: int
    dir: Path
    retry: bool = False


def _status(run_dir: Path) -> str | None:
    path = run_dir / "result.json"
    if not path.exists():
        return "INTERRUPTED" if (run_dir / STARTED).exists() else None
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
                if status is None:
                    out.append(spec)
                elif retry and status != OK:
                    out.append(RunSpec(show, setup, n, spec.dir, retry=True))
    return out


def run_group(cmd: list[str], log_path: Path, timeout_s: float) -> None:
    """Run cmd in its own process group; on a timeout or an interrupt kill the whole group (the editor's Codex and
    ffmpeg children too), so nothing keeps using plan quota after the run is recorded."""
    with log_path.open("w") as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            proc.wait(timeout=timeout_s)
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise


def subprocess_starter(spec: RunSpec, timeout_s: float) -> None:
    run_group([sys.executable, "-m", "bench.run_one", str(spec.show / "bench" / "claim.json"), spec.setup,
               str(spec.dir)], spec.dir / "stdout.log", timeout_s)


def _set_aside(run_dir: Path) -> None:
    k = 1
    while run_dir.with_name(f"{run_dir.name}.attempt-{k}").exists():
        k += 1
    run_dir.rename(run_dir.with_name(f"{run_dir.name}.attempt-{k}"))


def _claim(spec: RunSpec) -> bool:
    """Make the run dir this process's: False if another process already started it."""
    if spec.retry and spec.dir.exists():
        _set_aside(spec.dir)
    spec.dir.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(spec.dir / STARTED, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w") as f:
        json.dump({"pid": os.getpid(), "host": os.uname().nodename}, f)
    return True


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
        if not _claim(spec):
            print(f"skip: {spec.dir.name} was started by another process", flush=True)
            continue
        total = ledger.start(ledger_csv, spec)
        result = spec.dir / "result.json"
        print(f"run {total}: {spec.show.name} {spec.setup} #{spec.n}", flush=True)
        try:
            starter(spec, timeout_s)
        except subprocess.TimeoutExpired:
            _record(spec, "TIMEOUT", f"no result after {timeout_s / 60:.0f} minutes")
            continue
        if not result.exists():
            _record(spec, "CRASHED", "the run ended without writing result.json")
