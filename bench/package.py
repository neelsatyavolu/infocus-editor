"""One complete show package for the bench, made of symlinks: the main package's folders, plus seasonal themes
that live in their own package folders (Halloween). The source packages are never changed."""
from __future__ import annotations

import os
from pathlib import Path

SHOW_RESOURCES = Path("~/Downloads/InFocus/Show Resources").expanduser()
MAIN = SHOW_RESOURCES / "InFocus 2026 Package"
EXTRA_THEMES = {"Halloween": SHOW_RESOURCES / "InFocus Halloween 2026 Package"}


def _link(target: Path, link: Path) -> None:
    if link.is_symlink() and Path(os.readlink(link)) == target:
        return
    if link.is_symlink():
        link.unlink()
    link.symlink_to(target)


def bench_package(main: Path, themes: dict[str, Path], out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    for entry in main.iterdir():
        if entry.name != "Themes":
            _link(entry, out / entry.name)
    (out / "Themes").mkdir(exist_ok=True)
    for theme in (main / "Themes").iterdir() if (main / "Themes").is_dir() else []:
        _link(theme, out / "Themes" / theme.name)
    for name, folder in themes.items():
        if folder.is_dir() and not (main / "Themes" / name).exists():
            _link(folder, out / "Themes" / name)
    return out


def default() -> Path:
    """INFOCUS_PACKAGE if set, else the symlinked package in the corpus."""
    from bench.paths import corpus_root
    if os.environ.get("INFOCUS_PACKAGE"):
        return Path(os.environ["INFOCUS_PACKAGE"]).expanduser()
    return bench_package(MAIN, EXTRA_THEMES, corpus_root() / "package")
