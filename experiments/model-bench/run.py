"""Overnight model benchmark: every model x effort on the 10-21 golden show, one at a time, cheapest first.

    caffeinate -dimsu uv run python experiments/model-bench/run.py <bench_dir>

Each run is its own process (one.py) under <bench_dir>/runs/<slug>/. A run that already has result.json is
skipped, so restarting picks up where it stopped. score.py turns the run folders into the report.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIMEOUT_S = 110 * 60  # the editor's own run timeout is 75 min; leave room for render and verify

MATRIX: list[tuple[str, str, str]] = (
    [("codex", "gpt-6-luna", e) for e in ("low", "medium", "high", "xhigh")]
    + [("claude", "claude-haiku-5-5", e) for e in ("low", "medium", "high", "xhigh")]
    + [("codex", "gpt-6.1-sol", "low")]
    + [("codex", "gpt-6.2-sol", e) for e in ("low", "medium", "high", "xhigh")]
    + [("claude", "claude-sonnet-5-5", e) for e in ("low", "medium", "high", "xhigh")]
)


def slug(backend: str, model: str, effort: str) -> str:
    return f"{model}-{effort}"


def log(bench: Path, line: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with (bench / "bench.log").open("a") as f:
        f.write(f"{stamp} {line}\n")
    print(stamp, line, flush=True)


def main() -> None:
    bench = Path(sys.argv[1]).resolve()
    only = set(sys.argv[2:])
    (bench / "runs").mkdir(parents=True, exist_ok=True)
    for backend, model, effort in MATRIX:
        name = slug(backend, model, effort)
        if only and name not in only:
            continue
        out = bench / "runs" / name
        if (out / "result.json").exists():
            continue
        out.mkdir(parents=True, exist_ok=True)
        log(bench, f"start {name}")
        with (out / "stdout.log").open("w") as stdout:
            try:
                proc = subprocess.run([sys.executable, str(HERE / "one.py"), backend, model, effort, str(out)],
                                      stdout=stdout, stderr=subprocess.STDOUT, timeout=TIMEOUT_S,
                                      env=os.environ.copy(), check=False)
                log(bench, f"done {name} exit={proc.returncode}")
            except subprocess.TimeoutExpired:
                (out / "result.json").write_text(
                    f'{{"backend": "{backend}", "model": "{model}", "effort": "{effort}", '
                    f'"status": "TIMEOUT", "elapsed_s": {TIMEOUT_S}}}')
                log(bench, f"timeout {name}")
    log(bench, "all runs finished")


if __name__ == "__main__":
    main()
