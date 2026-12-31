"""Analyze the recordings before the agent starts (the skill's prep.py), so no model time is spent waiting for it.
Never fatal: prep.md tells the agent what's missing, and a show folder without it is analyzed by the agent."""
from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path

from editor.backends.proc import run_process
from editor.verify import VERIFY_DEPS

log = logging.getLogger(__name__)
TIMEOUT_S = 25 * 60


def preflight_command(skill_dir: Path, job_dir: Path) -> list[str]:
    deps = [part for dep in VERIFY_DEPS for part in ("--with", dep)]
    return ["uv", "run", "--quiet", *deps, "python", str(skill_dir / "scripts" / "prep.py"), str(job_dir)]


async def run_preflight(cfg, job_dir: Path, cancel: asyncio.Event, runner=run_process, timeout_s: float = TIMEOUT_S) -> bool:
    """True when everything it prepares is there. Stops with the job when `cancel` is set."""
    started = time.monotonic()
    env = {**os.environ, "INFOCUS_PACKAGE": str(cfg.package_dir), "INFOCUS_JOB_DIR": str(job_dir)}
    try:
        done = await asyncio.wait_for(
            runner(preflight_command(cfg.skill_dir, job_dir), env=env, cwd=job_dir, cancel=cancel,
                   on_line=lambda line: log.info("prep: %s", line)), timeout_s)
    except asyncio.TimeoutError:
        log.warning("prep: stopped after %.0f min; the agent analyzes the recordings itself", timeout_s / 60)
        return False
    except OSError as e:
        log.warning("prep: couldn't start: %s", e)
        return False
    if done.returncode and not done.cancelled:
        log.warning("prep: exit %d: %s", done.returncode, done.stderr_tail[-500:].strip())
    log.info("prep: %.0f s", time.monotonic() - started)
    return done.returncode == 0
