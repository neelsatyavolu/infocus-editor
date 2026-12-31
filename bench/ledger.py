"""The run budget's ledger: one appended line per agent run started by any process on this corpus's Mac.

The bench runs only on the Mac that holds the corpus. Studio-Mac test jobs go through the Portal, not the bench,
and are added by hand with `ledger.start` (host M04) when they finish. A lock doesn't reach across machines, so a
second Mac with its own corpus copy would need its ledger summed in before the budget means anything.

The line is written before the run starts, under an exclusive lock, so a crash or a second process can neither lose
nor double-count a run.
"""
from __future__ import annotations

import csv
import fcntl
import os
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FIELDS = ("started_at", "show", "setup", "n", "host")


def _lines(f: Any) -> int:
    f.seek(0)
    return max(0, sum(1 for _ in csv.reader(f)) - 1)  # minus the header


def start(path: Path, spec: Any) -> int:
    """Record that `spec` is starting; returns the total number of runs started, this one included."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", newline="") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            if os.fstat(f.fileno()).st_size == 0:  # tell() on a fresh append handle is 0 on macOS
                csv.writer(f).writerow(FIELDS)
            csv.writer(f).writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), spec.show.name,
                                    spec.setup, spec.n, socket.gethostname()])
            f.flush()
            return _lines(f)
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def count(path: Path) -> int:
    if not path.exists():
        return 0
    with path.open(newline="") as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        try:
            return _lines(f)
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
