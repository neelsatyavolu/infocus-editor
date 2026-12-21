from __future__ import annotations

import json
import multiprocessing
import subprocess
from pathlib import Path

import pytest

from bench import ledger, run


def _shows(tmp_path: Path, *dates: str) -> list[Path]:
    out = []
    for d in dates:
        show = tmp_path / "corpus" / d
        (show / "bench").mkdir(parents=True)
        (show / "bench" / "claim.json").write_text("{}")
        out.append(show)
    return out


def test_plan_skips_done_runs_and_retries_failed_ones_only_when_asked(tmp_path: Path):
    shows = _shows(tmp_path, "2026-12-04", "2026-12-09")
    runs_dir = tmp_path / "runs" / "set1"
    specs = run.plan(shows, ["sol-medium"], 1, runs_dir)
    assert [(s.show.name, s.setup, s.n) for s in specs] == [("2026-12-04", "sol-medium", 1),
                                                         ("2026-12-09", "sol-medium", 1)]
    specs[0].dir.mkdir(parents=True)
    (specs[0].dir / "result.json").write_text(json.dumps({"status": "REVIEW"}))
    specs[1].dir.mkdir(parents=True)
    (specs[1].dir / "result.json").write_text(json.dumps({"status": "CRASHED"}))
    assert run.plan(shows, ["sol-medium"], 1, runs_dir) == []
    assert [s.show.name for s in run.plan(shows, ["sol-medium"], 1, runs_dir, retry=True)] == ["2026-12-09"]


def test_plan_repeats_and_rejects_unknown_setups(tmp_path: Path):
    shows = _shows(tmp_path, "2026-12-04")
    assert [s.n for s in run.plan(shows, ["sol-low"], 2, tmp_path / "r")] == [1, 2]
    with pytest.raises(ValueError, match="sol-high"):
        run.plan(shows, ["sol-high"], 1, tmp_path / "r")


def _start_one(path: str) -> int:
    spec = run.RunSpec(Path("show"), "sol-low", 1, Path("dir"))
    return ledger.start(Path(path), spec)


def test_ledger_counts_across_processes(tmp_path: Path):
    path = tmp_path / "ledger.csv"
    with multiprocessing.get_context("spawn").Pool(2) as pool:
        totals = pool.map(_start_one, [str(path)] * 2)
    assert sorted(totals) == [1, 2]
    assert ledger.count(path) == 2


def _fill(path: Path, n: int) -> None:
    for _ in range(n):
        ledger.start(path, run.RunSpec(Path("x"), "sol-low", 1, Path("d")))


def _ok_starter(spec: run.RunSpec, timeout_s: float) -> None:
    spec.dir.mkdir(parents=True, exist_ok=True)
    (spec.dir / "result.json").write_text(json.dumps({"status": "REVIEW"}))


def test_budget_refuses_past_110_and_never_past_130(tmp_path: Path):
    path = tmp_path / "ledger.csv"
    specs = run.plan(_shows(tmp_path, "2026-12-04"), ["sol-low"], 1, tmp_path / "runs")
    _fill(path, 110)
    with pytest.raises(run.BudgetError, match="110"):
        run.execute(specs, path, starter=_ok_starter)
    run.execute(specs, path, starter=_ok_starter, over_budget=True)
    assert ledger.count(path) == 111
    _fill(path, 19)
    more = run.plan(_shows(tmp_path, "2026-12-09"), ["sol-low"], 1, tmp_path / "runs")
    with pytest.raises(run.BudgetError, match="130"):
        run.execute(more, path, starter=_ok_starter, over_budget=True)


def test_a_timed_out_run_is_recorded_and_counted(tmp_path: Path):
    path = tmp_path / "ledger.csv"
    specs = run.plan(_shows(tmp_path, "2026-12-04"), ["sol-medium"], 1, tmp_path / "runs")

    def slow(spec: run.RunSpec, timeout_s: float) -> None:
        raise subprocess.TimeoutExpired("bench.run_one", timeout_s)

    run.execute(specs, path, starter=slow)
    result = json.loads((specs[0].dir / "result.json").read_text())
    assert result["status"] == "TIMEOUT"
    assert ledger.count(path) == 1


def test_a_run_that_dies_without_a_result_is_crashed(tmp_path: Path):
    path = tmp_path / "ledger.csv"
    specs = run.plan(_shows(tmp_path, "2026-12-04"), ["sol-medium"], 1, tmp_path / "runs")
    run.execute(specs, path, starter=lambda spec, timeout_s: None)
    assert json.loads((specs[0].dir / "result.json").read_text())["status"] == "CRASHED"


def test_a_run_killed_before_its_result_is_not_planned_again_without_retry(tmp_path: Path):
    shows = _shows(tmp_path, "2026-12-04")
    specs = run.plan(shows, ["sol-medium"], 1, tmp_path / "runs")

    def killed(spec: run.RunSpec, timeout_s: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run.execute(specs, tmp_path / "ledger.csv", starter=killed)
    assert run.plan(shows, ["sol-medium"], 1, tmp_path / "runs") == []
    assert len(run.plan(shows, ["sol-medium"], 1, tmp_path / "runs", retry=True)) == 1


def test_a_run_another_process_has_started_is_skipped_and_not_counted(tmp_path: Path):
    specs = run.plan(_shows(tmp_path, "2026-12-04"), ["sol-medium"], 1, tmp_path / "runs")
    specs[0].dir.mkdir(parents=True)
    (specs[0].dir / run.STARTED).write_text("{}")
    calls = []
    run.execute(specs, tmp_path / "ledger.csv", starter=lambda spec, t: calls.append(spec))
    assert calls == [] and ledger.count(tmp_path / "ledger.csv") == 0


def test_a_retry_starts_in_an_empty_dir_and_keeps_the_earlier_attempt(tmp_path: Path):
    shows = _shows(tmp_path, "2026-12-04")
    runs_dir = tmp_path / "runs"
    spec = run.plan(shows, ["sol-medium"], 1, runs_dir)[0]
    spec.dir.mkdir(parents=True)
    (spec.dir / "result.json").write_text(json.dumps({"status": "CRASHED"}))
    (spec.dir / "jobs").mkdir()
    seen = []
    run.execute(run.plan(shows, ["sol-medium"], 1, runs_dir, retry=True), tmp_path / "ledger.csv",
                starter=lambda s, t: seen.append(sorted(p.name for p in s.dir.iterdir())))
    assert seen == [[run.STARTED]]
    assert (runs_dir / f"{spec.dir.name}.attempt-1" / "jobs").is_dir()


def test_a_timeout_kills_the_whole_process_group(tmp_path: Path):
    marker = tmp_path / "grandchild-alive"
    script = (f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', "
              f"\"import time; time.sleep(3); open({str(marker)!r}, 'w')\"]); time.sleep(30)")
    with pytest.raises(subprocess.TimeoutExpired):
        run.run_group([__import__("sys").executable, "-c", script], tmp_path / "out.log", timeout_s=1)
    import time
    time.sleep(3.5)
    assert not marker.exists()
