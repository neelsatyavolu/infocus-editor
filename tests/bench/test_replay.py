import io
import json
import tarfile
from pathlib import Path

import pytest

from bench.replay import newest_bundle, rebuild, relocate


def bundle(path: Path, files: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as t:
        for name, value in files.items():
            data = json.dumps(value).encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def corpus_show(tmp_path: Path) -> Path:
    show = tmp_path / "corpus" / "2026-01-02"
    for rel in ("recordings/Center.mov", "recordings/Left.mov", "packages/01-x.mp4", "bench/claim.json"):
        (show / rel).parent.mkdir(parents=True, exist_ok=True)
        (show / rel).write_bytes(b"x")
    (show / "bench/claim.json").write_text(json.dumps(
        {"brief": {"sources": [{"path": "Shows/Left.mov"}, {"path": "Shows/Center.mov"}]}}))
    old = "/Users/other/jobs/j1"
    bundle(show / "debug" / "j1-v1-zz.tar.gz", {
        "brief.json": {"showDir": f"{old}/show", "packageDir": "/Users/other/package", "output": f"{old}/out/v1.mp4"},
        "show/edl.json": {"package": "/Users/other/package", "segments": [
            {"id": "a", "kind": "source", "card": {"image": f"{old}/show/analysis/media/q.png"}}],
            "recordings": [{"files": [{"path": f"{old}/src/01.mov"}]}],
            "overlays": [{"id": "gone", "file": f"{old}/show/Graphics/fixes/f.mov"}, {"id": "kept", "render": {}}]},
        "show/layout.json": {"x": 1}, "show/check/verify.json": {"pass": True}})
    return show


def test_a_replay_job_points_at_this_macs_files(tmp_path):
    made = []
    job = rebuild(corpus_show(tmp_path), tmp_path / "out", tmp_path / "pkg", made.append)
    edl = json.loads((job / "show/edl.json").read_text())
    assert edl["package"] == str(tmp_path / "pkg")
    first = Path(edl["recordings"][0]["files"][0]["path"])
    assert first == job / "src/01.mov" and first.resolve().name == "Left.mov"       # numbered in the claim's order
    assert (job / "packages/01-x.mp4").exists()
    assert made == [job / "show/analysis/media/q.png"]
    assert [o["id"] for o in edl["overlays"]] == ["kept"]
    assert not (job / "show/layout.json").exists() and not (job / "show/check").exists()   # outputs are made again


def test_the_newest_bundle_is_picked_by_its_time_not_its_name(tmp_path):
    for name in ("b-v1-a0.tar.gz", "a-v10-b0.tar.gz", "a-v9-zz.tar.gz"):
        (tmp_path / "debug").mkdir(exist_ok=True)
        (tmp_path / "debug" / name).touch()
    assert newest_bundle(tmp_path).name == "a-v9-zz.tar.gz"


def test_relocate_only_swaps_whole_path_prefixes():
    assert relocate({"a": ["/x/job/s", "/x/job2/s"]}, [("/x/job", "/y")]) == {"a": ["/y/s", "/x/job2/s"]}


def test_ignored_sources_dont_take_a_number(tmp_path):
    show = corpus_show(tmp_path)
    (show / "bench/claim.json").write_text(json.dumps({"brief": {"sources": [
        {"path": "Shows/Left.mov", "role": "ignore"}, {"path": "Shows/Center.mov", "role": "auto"}]}}))
    job = rebuild(show, tmp_path / "out", tmp_path / "pkg", lambda p: None)
    assert (job / "src/01.mov").resolve().name == "Center.mov" and not (job / "src/02.mov").exists()


def test_it_never_replaces_the_show_it_reads(tmp_path):
    show = corpus_show(tmp_path)
    with pytest.raises(ValueError, match="corpus"):
        rebuild(show, show.parent, tmp_path / "pkg", lambda p: None)
    assert (show / "recordings/Left.mov").exists()


def test_links_work_from_a_relative_corpus(tmp_path, monkeypatch):
    corpus_show(tmp_path)
    monkeypatch.chdir(tmp_path)
    job = rebuild(Path("corpus/2026-01-02"), Path("out"), tmp_path / "pkg", lambda p: None)
    assert (job / "src/01.mov").exists() and (job / "packages/01-x.mp4").exists()


def test_a_bundle_from_a_run_with_no_edit_is_refused(tmp_path):
    show = corpus_show(tmp_path)
    bundle(show / "debug" / "j1-v2-zzz.tar.gz", {"brief.json": {"showDir": "/a/show", "packageDir": "/p"}})
    with pytest.raises(FileNotFoundError, match="edl.json"):
        rebuild(show, tmp_path / "out", tmp_path / "pkg", lambda p: None)


def test_a_link_where_the_job_goes_is_refused_and_what_it_points_at_kept(tmp_path):
    show = corpus_show(tmp_path)
    (tmp_path / "other").mkdir()
    (tmp_path / "other/keep.txt").write_text("mine")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / show.name).symlink_to(tmp_path / "other")
    with pytest.raises(ValueError, match="link"):
        rebuild(show, tmp_path / "out", tmp_path / "pkg", lambda p: None)
    assert (tmp_path / "other/keep.txt").exists()


def test_a_package_given_as_a_relative_path_is_written_in_full(tmp_path, monkeypatch):
    show = corpus_show(tmp_path)
    monkeypatch.chdir(tmp_path)
    job = rebuild(show, tmp_path / "out", Path("pkg"), lambda p: None)
    assert json.loads((job / "show/edl.json").read_text())["package"] == str(tmp_path / "pkg")


def test_it_never_replaces_the_package(tmp_path):
    pkg = tmp_path / "out/2026-01-02"
    (pkg / "sets").mkdir(parents=True)
    for package in (pkg, pkg / "sets"):
        with pytest.raises(ValueError, match="package"):
            rebuild(corpus_show(tmp_path), tmp_path / "out", package, lambda p: None)
    assert (pkg / "sets").exists()
