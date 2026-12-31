"""One bench run: the real editor edits one corpus show from its rebuilt claim, with Codex gpt-6.2-sol.

    uv run python -m bench.run_one <claim.json> <sol-low|sol-medium> <run_dir>

Uses this Mac's Codex login (~/.codex/auth.json, symlinked into a private CODEX_HOME, and handed back if Codex
refreshes it). The model and effort are set on the backend module, so production code is unchanged. The Portal and
Drive are the golden test's fakes: nothing leaves the Mac except the agent's own requests. Writes result.json.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from bench.run import SETUPS

REPO = Path(__file__).resolve().parents[1]
CODEX_AUTH = Path("~/.codex/auth.json").expanduser()


def scrub_env() -> None:
    """Drop the parent agent session's variables so the child CLI acts like a fresh login."""
    for key in list(os.environ):
        if key == "CLAUDECODE" or key.startswith("CLAUDE_CODE_") or key in ("CLAUDE_EFFORT", "CLAUDE_PID"):
            del os.environ[key]
    os.environ.pop("ANTHROPIC_API_KEY", None)


def make_data_dir(out: Path) -> Path:
    data = out / "data"
    home = data / "codex-home"
    home.mkdir(parents=True, exist_ok=True)
    link = home / "auth.json"
    if not link.exists():
        link.symlink_to(CODEX_AUTH)
    return data


def restore_codex_auth(data: Path) -> None:
    """If Codex refreshed its login by replacing the symlink, hand the newer token back to ~/.codex."""
    auth = data / "codex-home" / "auth.json"
    if auth.exists() and not auth.is_symlink():
        shutil.copy2(auth, CODEX_AUTH)


async def edit(raw: dict[str, Any], out: Path, package: Path) -> dict[str, Any]:
    from editor.backends import BackendPool
    from editor.backends.codex import CodexBackend
    from editor.portal import parse_claim
    from editor.runner import RunnerDeps, run_job
    from tests.helpers import make_config
    from tests.test_golden import FakePortal, LocalDrive

    data = make_data_dir(out)
    cfg = make_config(out, data_dir=data, work_root=out / "jobs", package_dir=package, agents=("codex",),
                      repo_root=REPO)
    pool = BackendPool([CodexBackend(cfg)], cfg.agents)
    claim = parse_claim(raw)
    if claim is None:
        raise ValueError("the claim doesn't parse")
    portal = FakePortal(out / "nas")
    portal.expect(raw["brief"])
    started = time.time()
    try:
        report = await run_job(RunnerDeps(cfg=cfg, portal=portal, drive=LocalDrive(), pool=pool), claim)
    finally:
        restore_codex_auth(data)
    return {"status": report.status, "message": report.message, "elapsed_s": round(time.time() - started, 1),
            "started": started, "completed": portal.completed, "failed": portal.failed,
            "progress": portal.progress_log}


def main(argv: list[str]) -> None:
    claim_path, setup, out_dir = argv
    from editor.backends import codex
    from bench.package import default as bench_package
    model, effort = SETUPS[setup]
    codex.MODEL, codex.EFFORT = model, effort
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    scrub_env()
    result: dict[str, Any] = {"backend": "codex", "model": model, "effort": effort, "setup": setup}
    try:
        result.update(asyncio.run(edit(json.loads(Path(claim_path).read_text()), out, bench_package())))
    except Exception as e:  # recorded, so an overnight set moves on
        result.update(status="CRASHED", message=f"{e.__class__.__name__}: {e}")
    (out / "result.json").write_text(json.dumps(result, indent=2, default=str))
    print(result["status"], result.get("elapsed_s"), str(result.get("message") or "")[:300])


if __name__ == "__main__":
    main(sys.argv[1:])
