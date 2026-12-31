"""The worker analyzes the recordings before the agent starts, and carries on without it when that fails."""
import asyncio

from editor.backends.proc import ProcResult
from editor.preflight import run_preflight
from tests.helpers import make_config


def preflight(tmp_path, runner, **kw):
    return asyncio.run(run_preflight(make_config(tmp_path), tmp_path, asyncio.Event(), runner=runner, **kw))


def test_it_runs_the_skills_prep_on_the_job(tmp_path):
    seen = {}

    async def runner(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"])
        return ProcResult(0, "")
    assert preflight(tmp_path, runner) is True
    assert seen["cmd"][-2].endswith("prep.py") and seen["cmd"][-1] == str(tmp_path)
    assert seen["env"]["INFOCUS_JOB_DIR"] == str(tmp_path)


def test_a_failure_a_hang_and_a_missing_uv_never_end_the_job(tmp_path):
    async def fails(cmd, **kw):
        return ProcResult(1, "boom")

    async def hangs(cmd, **kw):
        await asyncio.sleep(60)

    async def missing(cmd, **kw):
        raise FileNotFoundError("uv")
    assert preflight(tmp_path, fails) is False
    assert preflight(tmp_path, hangs, timeout_s=0.05) is False
    assert preflight(tmp_path, missing) is False
