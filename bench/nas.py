"""Reading files off the InFocus Drive NAS over SSH (Cloudflare Access), without writing anything there.

A file is looked for at its live Drive path first, then in the share's `#recycle/` (the semester reset of
2026-12-18 moved `Shows/` and `Package Storage/Shows/` there; the bin empties 30 days after a delete).
Files stream with `cat` / `tail -c +N` rather than rsync: macOS ships openrsync, which the Drive's own docs avoid.
SSHPASS must hold the NAS password (see CLAUDE.md); it is never printed.
"""
from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

NAS_HOST = "neel@ssh.infocuspaly.com"
NAS_ROOT = "/volume2/InFocus Drive"
RECYCLE = f"{NAS_ROOT}/#recycle"
NAS_SSH = Path("~/Documents/GitHub/infocus-drive/scripts/nas-ssh.sh").expanduser()
TRIES = 3

Run = Callable[..., subprocess.CompletedProcess]


class NasError(Exception):
    pass


@dataclass(frozen=True)
class Remote:
    path: str  # absolute path on the NAS
    size: int


def ssh_args(remote_cmd: str) -> list[str]:
    return [str(NAS_SSH), "-o", "ProxyCommand=cloudflared access ssh --hostname %h", "-o", "PubkeyAuthentication=no",
            "-o", "ConnectTimeout=30", "-o", "ServerAliveInterval=30", NAS_HOST, remote_cmd]


def _candidates(drive_path: str) -> tuple[str, str]:
    return f"{NAS_ROOT}/{drive_path}", f"{RECYCLE}/{drive_path}"


def _stat(nas_paths: list[str]) -> str:
    return f"stat -c '%s\t%n' {' '.join(shlex.quote(p) for p in nas_paths)} 2>/dev/null; true"


def stat_command(drive_paths: list[str]) -> str:
    return _stat([c for p in drive_paths for c in _candidates(p)])


def _checked(proc: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    """ssh exits 255 when it can't connect or log in; the remote command itself always exits 0."""
    if proc.returncode == 255:
        raise NasError("ssh to the NAS failed (Cloudflare Access session or SSHPASS?)")
    return proc


def _sizes(command: str, run: Run) -> dict[str, int]:
    proc = _checked(run(ssh_args(command), capture_output=True, check=False))
    seen: dict[str, int] = {}
    for line in proc.stdout.decode().splitlines():
        size, _, name = line.partition("\t")
        if size.isdigit():
            seen[name] = int(size)
    return seen


def renamed_match(drive_path: str, found: list[str]) -> str | None:
    """The recycled copy of drive_path whose folders the bin may have renamed `<name>.#<n>`; same file name."""
    want = f"{RECYCLE}/{drive_path}".split("/")
    for path in found:
        got = path.split("/")
        if len(got) == len(want) and got[-1] == want[-1] and all(
                g == w or re.fullmatch(re.escape(w) + r"\.#\d+", g) for g, w in zip(got[:-1], want[:-1])):
            return path
    return None


def _renamed(drive_paths: list[str], run: Run) -> dict[str, str]:
    """For each path, the recycled copy under renamed folders, found with one `find` per path."""
    out: dict[str, str] = {}
    for p in drive_paths:
        top, _, rest = p.partition("/")
        if not rest:
            continue
        cmd = f"find {shlex.quote(f'{RECYCLE}/{top}')} -name {shlex.quote(p.rsplit('/', 1)[-1])} 2>/dev/null; true"
        proc = _checked(run(ssh_args(cmd), capture_output=True, check=False))
        hit = renamed_match(p, proc.stdout.decode().splitlines())
        if hit:
            out[p] = hit
    return out


def locate(drive_paths: list[str], run: Run = subprocess.run) -> dict[str, Remote]:
    """Where each Drive path is on the NAS now (live first, else the recycle bin, else under folders the bin
    renamed) and its size."""
    if not drive_paths:
        return {}
    seen = _sizes(stat_command(drive_paths), run)
    found = {}
    for p in drive_paths:
        for c in _candidates(p):
            if c in seen:
                found[p] = Remote(c, seen[c])
                break
    renamed = _renamed([p for p in drive_paths if p not in found], run)
    if renamed:
        sizes = _sizes(_stat(list(renamed.values())), run)
        found.update({p: Remote(r, sizes[r]) for p, r in renamed.items() if r in sizes})
    return found


def list_names(drive_dir: str, run: Run = subprocess.run) -> list[str]:
    """File names in a Drive folder, live and recycled together."""
    live, recycled = (shlex.quote(c) for c in _candidates(drive_dir))
    proc = _checked(run(ssh_args(f"ls -1 {live} {recycled} 2>/dev/null; true"), capture_output=True, check=False))
    return sorted({n for n in proc.stdout.decode().splitlines() if n and not n.endswith(":")})


def pull(remote: Remote, dest: Path, run: Run = subprocess.run,
         wait: Callable[[float], None] = time.sleep) -> Path:
    """Copy one NAS file to dest, resuming a `.part` left by an earlier try; the size must match."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(TRIES):
        have = part.stat().st_size if part.exists() else 0
        if have < remote.size:
            with part.open("ab") as out:
                proc = run(ssh_args(f"tail -c +{have + 1} {shlex.quote(remote.path)}"), stdout=out,
                           stderr=subprocess.DEVNULL, check=False)
            if proc.returncode != 0:
                wait(5 * (attempt + 1))
                continue
        got = part.stat().st_size
        if got != remote.size:
            part.unlink()
            raise NasError(f"{remote.path}: size {got} after copy, expected {remote.size}")
        part.rename(dest)
        return dest
    raise NasError(f"{remote.path}: copy failed {TRIES} times")
