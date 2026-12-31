from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from bench import nas


def done(stdout: bytes = b"", code: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=b"")


def test_ssh_args_go_through_access_without_keys():
    args = nas.ssh_args("true")
    assert args[0] == str(nas.NAS_SSH)
    assert "ProxyCommand=cloudflared access ssh --hostname %h" in args
    assert "PubkeyAuthentication=no" in args
    assert args[-2:] == [nas.NAS_HOST, "true"]


def test_remote_quote_keeps_spaces_parens_and_apostrophes():
    path = "Shows/InFocus Show 10-21-2026 (1) Theo's.mov"
    cmd = nas.stat_command([path])
    # the remote shell must see each candidate as one word
    assert "'/volume2/InFocus Drive/Shows/InFocus Show 10-21-2026 (1) Theo'\"'\"'s.mov'" in cmd
    assert "'/volume2/InFocus Drive/#recycle/Shows/InFocus Show 10-21-2026 (1) Theo'\"'\"'s.mov'" in cmd


def test_locate_prefers_live_then_recycle():
    out = (b"100\t/volume2/InFocus Drive/#recycle/Shows/a.mov\n"
           b"200\t/volume2/InFocus Drive/Shows/b.mov\n"
           b"150\t/volume2/InFocus Drive/#recycle/Shows/b.mov\n")
    found = nas.locate(["Shows/a.mov", "Shows/b.mov", "Shows/gone.mov"], run=lambda *a, **k: done(out))
    assert found["Shows/a.mov"] == nas.Remote("/volume2/InFocus Drive/#recycle/Shows/a.mov", 100)
    assert found["Shows/b.mov"] == nas.Remote("/volume2/InFocus Drive/Shows/b.mov", 200)
    assert "Shows/gone.mov" not in found


def test_pull_resumes_from_partial_file(tmp_path: Path):
    dest = tmp_path / "a.mov"
    (tmp_path / "a.mov.part").write_bytes(b"12345")
    calls = []

    def run(args, stdout=None, **kw):
        calls.append(args[-1])
        stdout.write(b"67890")
        return done()

    nas.pull(nas.Remote("/volume2/InFocus Drive/Shows/a.mov", 10), dest, run=run)
    assert dest.read_bytes() == b"1234567890"
    assert "tail -c +6 " in calls[0]


def test_pull_retries_then_raises(tmp_path: Path):
    attempts = []

    def run(args, stdout=None, **kw):
        attempts.append(1)
        return done(code=255)

    with pytest.raises(nas.NasError):
        nas.pull(nas.Remote("/x/a.mov", 10), tmp_path / "a.mov", run=run, wait=lambda s: None)
    assert len(attempts) == 3


def test_pull_retries_after_transient_failure(tmp_path: Path):
    codes = iter([255, 0])

    def run(args, stdout=None, **kw):
        code = next(codes)
        if code == 0:
            stdout.write(b"0123456789")
        return done(code=code)

    dest = nas.pull(nas.Remote("/x/a.mov", 10), tmp_path / "a.mov", run=run, wait=lambda s: None)
    assert dest.stat().st_size == 10


def test_pull_rejects_wrong_size(tmp_path: Path):
    def run(args, stdout=None, **kw):
        stdout.write(b"012")
        return done()

    with pytest.raises(nas.NasError, match="size"):
        nas.pull(nas.Remote("/x/a.mov", 10), tmp_path / "a.mov", run=run, wait=lambda s: None)


def test_ssh_failure_is_an_error_not_missing_files():
    with pytest.raises(nas.NasError, match="ssh"):
        nas.locate(["Shows/a.mov"], run=lambda *a, **k: done(code=255))
    with pytest.raises(nas.NasError, match="ssh"):
        nas.list_names("Shows", run=lambda *a, **k: done(code=255))


def test_renamed_match_allows_recycle_suffix_on_folders():
    found = ["/volume2/InFocus Drive/#recycle/Package Storage/Cycle 2/Lodge.#1/Final Cut/Lodge.mp4",
             "/volume2/InFocus Drive/#recycle/Package Storage/Cycle 20/Lodge/Final Cut/Lodge.mp4"]
    assert nas.renamed_match("Package Storage/Cycle 2/Lodge/Final Cut/Lodge.mp4", found) == found[0]
    assert nas.renamed_match("Package Storage/Cycle 3/Lodge/Final Cut/Lodge.mp4", found) is None
    assert nas.renamed_match("Package Storage/Cycle 2/Lodge/Final Cut/Lodge 2.mp4", found) is None


def test_locate_falls_back_to_renamed_folders():
    renamed = "/volume2/InFocus Drive/#recycle/Package Storage/C/Lodge.#1/Lodge.mp4"
    calls: list[str] = []

    def run(args, **kw):
        cmd = args[-1]
        calls.append(cmd)
        if cmd.startswith("find"):
            assert "'/volume2/InFocus Drive/#recycle/Package Storage'" in cmd and "-name Lodge.mp4" in cmd
            return done(renamed.encode() + b"\n")
        if renamed in cmd:
            return done(b"42\t" + renamed.encode() + b"\n")
        return done(b"")

    found = nas.locate(["Package Storage/C/Lodge/Lodge.mp4"], run=run)
    assert found["Package Storage/C/Lodge/Lodge.mp4"] == nas.Remote(renamed, 42)
    assert len(calls) == 3
