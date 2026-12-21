"""One benchmark run: the real editor edits the 10-21 golden show with one backend, model and effort.

    uv run python experiments/model-bench/one.py <codex|claude> <model> <effort> <out_dir>

Uses the logged-in CLIs: Codex's ~/.codex/auth.json (symlinked into a private CODEX_HOME) and the Claude
login in $BENCH_CLAUDE_CONFIG (no OAuth token is passed, so the CLI refreshes its own login).
Model and effort are patched onto the backend modules, so production code is unchanged. Writes result.json.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import shutil
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

FIXTURE = Path("~/InFocusEditor/fixtures/2026-10-21").expanduser()
CODEX_AUTH = Path("~/.codex/auth.json").expanduser()
DUMMY_TOKEN = "sk-ant-oat01-" + "x" * 48  # only makes the backend look connected; never sent anywhere


def scrub_env() -> None:
    """Drop the parent Claude Code session's variables so the child CLI acts like a fresh login."""
    for key in list(os.environ):
        if key == "CLAUDECODE" or (key.startswith("CLAUDE_CODE_") and key != "CLAUDE_CODE_OAUTH_TOKEN"):
            del os.environ[key]
    for key in ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_EFFORT", "CLAUDE_PID", "CLAUDE_PLUGIN_DATA", "ANTHROPIC_API_KEY"):
        os.environ.pop(key, None)


def patch_backends(backend: str, model: str, effort: str, claude_config: str) -> None:
    from editor.backends import claude, codex
    if backend == "codex":
        codex.MODEL, codex.EFFORT = model, effort
        return
    claude.MODEL, claude.EFFORT = model, effort
    original = claude.build_options

    def build_options(*args, **kwargs):
        opts = original(*args, **kwargs)
        env = {k: v for k, v in opts.env.items() if k != "CLAUDE_CODE_OAUTH_TOKEN"}
        env["CLAUDE_CONFIG_DIR"] = claude_config
        return dataclasses.replace(opts, env=env)

    claude.build_options = build_options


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


async def edit(backend: str, out: Path, package: Path) -> dict:
    from editor.backends import BackendPool
    from editor.backends.claude import ClaudeBackend
    from editor.backends.codex import CodexBackend
    from editor.keychain import MemoryKeychain
    from editor.portal import parse_claim
    from editor.runner import RunnerDeps, run_job
    from tests.helpers import make_config
    from tests.test_golden import FakePortal, LocalDrive

    data = make_data_dir(out)
    cfg = make_config(out, data_dir=data, work_root=out / "jobs", package_dir=package,
                      agents=(backend,), repo_root=REPO)
    agent = CodexBackend(cfg) if backend == "codex" else \
        ClaudeBackend(cfg, MemoryKeychain({"claude_oauth_token": DUMMY_TOKEN}))
    pool = BackendPool([agent], cfg.agents)
    raw = json.loads((FIXTURE / "golden" / "claim.json").read_text())
    claim = parse_claim(raw)
    portal = FakePortal(out / "nas")
    portal.expect(raw["brief"])
    started = time.time()
    try:
        report = await run_job(RunnerDeps(cfg=cfg, portal=portal, drive=LocalDrive(), pool=pool), claim)
    finally:
        restore_codex_auth(data)
    return {
        "status": report.status, "message": report.message, "elapsed_s": round(time.time() - started, 1),
        "started": started, "completed": portal.completed, "failed": portal.failed,
        "progress": portal.progress_log,
    }


def main() -> None:
    backend, model, effort, out_dir = sys.argv[1:5]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    scrub_env()
    patch_backends(backend, model, effort, os.environ["BENCH_CLAUDE_CONFIG"])
    package = Path(os.environ["BENCH_PACKAGE"])
    result = {"backend": backend, "model": model, "effort": effort}
    try:
        result.update(asyncio.run(edit(backend, out, package)))
    except Exception as e:  # recorded, so the overnight loop moves on
        result.update(status="CRASHED", message=f"{e.__class__.__name__}: {e}")
    (out / "result.json").write_text(json.dumps(result, indent=2, default=str))
    print(result["status"], result.get("elapsed_s"), result.get("message", "")[:300])


if __name__ == "__main__":
    main()
