"""Where the corpus lives: outside the repo, since it holds footage and producers' messages."""
from __future__ import annotations

import os
from pathlib import Path


def corpus_root() -> Path:
    return Path(os.environ.get("INFOCUS_CORPUS") or Path.home() / "InFocusEditor" / "corpus")


def show_dir(date: str) -> Path:
    return corpus_root() / date
