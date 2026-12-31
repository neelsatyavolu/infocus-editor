"""common.ensure_tool: a Swift helper is compiled on first use and again when an update changes its source."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import common  # noqa: E402


def test_it_is_compiled_once_and_again_after_an_update(tmp_path, monkeypatch):
    built = []

    def compile_it(cmd, **_):
        built.append(cmd)
        Path(cmd[cmd.index("-o") + 1]).touch()
    monkeypatch.setattr(common, "SCRIPTS", str(tmp_path))
    monkeypatch.setattr(common.subprocess, "run", compile_it)
    source = tmp_path / "anchor_matte.swift"
    source.touch()
    os.utime(source, (1000, 1000))
    common.ensure_tool("anchor_matte")
    exe = common.ensure_tool("anchor_matte")
    assert len(built) == 1 and os.path.exists(exe)
    os.utime(source, (4e9, 4e9))
    common.ensure_tool("anchor_matte")
    assert len(built) == 2
