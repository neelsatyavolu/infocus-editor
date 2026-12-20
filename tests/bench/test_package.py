from __future__ import annotations

from pathlib import Path

from bench import package


def test_bench_package_links_the_main_package_and_separate_themes(tmp_path: Path):
    main = tmp_path / "InFocus 2026 Package"
    (main / "Themes" / "Christmas").mkdir(parents=True)
    (main / "_Working Files").mkdir()
    halloween = tmp_path / "InFocus Halloween 2026 Package"
    (halloween / "03 Intro & Outro").mkdir(parents=True)
    out = package.bench_package(main, {"Halloween": halloween}, tmp_path / "bench-package")
    assert (out / "_Working Files").resolve() == (main / "_Working Files").resolve()
    assert (out / "Themes" / "Christmas").resolve() == (main / "Themes" / "Christmas").resolve()
    assert (out / "Themes" / "Halloween" / "03 Intro & Outro").is_dir()
    assert not (main / "Themes" / "Halloween").exists()  # the source package is never changed
    assert package.bench_package(main, {"Halloween": halloween}, tmp_path / "bench-package") == out  # idempotent
