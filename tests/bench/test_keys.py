from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

from bench import keys
from bench.inventory import ShowRecord

EDL = {"show": "InFocus Show 2026-12-04", "fps": "60000/1001", "segments": [
    {"id": "intro", "kind": "file", "path": "{PACKAGE}/intro.mp4"},
    {"id": "open", "kind": "source", "cam": "M", "in": 1158, "out": 1890},
    {"id": "math", "kind": "source", "cam": "R", "in": 1890, "out": 8242},
    {"id": "outro", "kind": "file", "path": "{PACKAGE}/outro.mp4"}]}
BRIEF = {"jobId": "j1", "showDate": "2026-12-04", "announcements": ["a"]}


def bundle(path: Path, files: dict[str, dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as t:
        for name, obj in files.items():
            data = json.dumps(obj).encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
    return path


def record(version: int = 3) -> ShowRecord:
    job = {"id": "j1", "showDate": "2026-12-04", "version": version}
    return ShowRecord("2026-12-04", (job,), "j1", {"videoId": "y"}, False, ())


def test_editor_key_bounds_and_origin():
    key = keys.editor_key({"edl": EDL}, record(3))
    assert (key["intro_end"], key["outro_start"]) == (1158, 8242)
    assert key["origin"] == "editor v3"
    assert key["cut_tolerance_frames"] == 60
    assert key["segments"] == EDL["segments"]


def test_bundle_for_version_picks_newest_stamp(tmp_path: Path):
    debug = tmp_path / "debug"
    for stamp in ("mx8ipq1d", "mx8jxwmg"):  # base-36 claim times; the second is later
        bundle(debug / f"j1-v2-{stamp}.tar.gz", {})
    bundle(debug / "j1-v1-mx9zzzzz.tar.gz", {})
    assert keys.bundle_for_version(tmp_path, "j1", 2).name == "j1-v2-mx8jxwmg.tar.gz"


def test_missing_bundle_returns_none(tmp_path: Path):
    assert keys.bundle_for_version(tmp_path, "j1", 1) is None


def test_read_bundle(tmp_path: Path):
    tar = bundle(tmp_path / "b.tar.gz", {"show/edl.json": EDL, "brief.json": BRIEF, "result.json": {"ok": 1}})
    got = keys.read_bundle(tar)
    assert got["edl"] == EDL and got["brief"] == BRIEF and got["result"] == {"ok": 1}
    assert got["recordings"] is None


def test_write_key_matches_fixture_shape(tmp_path: Path):
    key = keys.editor_key({"edl": EDL}, record())
    keys.write_key(tmp_path, key, keys.claim_for(BRIEF, record()))
    claim = json.loads((tmp_path / "golden" / "claim.json").read_text())
    assert set(claim) == {"kind", "job", "brief", "downloads"}
    assert claim["job"]["id"] == "j1" and claim["job"]["showDate"] == "2026-12-04"
    assert json.loads((tmp_path / "golden" / "expected.json").read_text())["origin"] == "editor v3"


def test_edl_seconds_counts_source_frames_and_file_lengths():
    lengths = {"{PACKAGE}/intro.mp4": 5.0, "{PACKAGE}/outro.mp4": 4.0}
    seconds = keys.edl_seconds(EDL, lambda path: lengths[path])
    assert abs(seconds - (9.0 + (8242 - 1158) * 1001 / 60000)) < 1e-6


def test_aired_file_skips_partial_downloads(tmp_path: Path):
    assert keys.aired_file(tmp_path) is None
    (tmp_path / "aired.mp4.part").write_bytes(b"x")
    (tmp_path / "aired.f137.mp4").write_bytes(b"x")
    assert keys.aired_file(tmp_path) is None
    (tmp_path / "aired.mp4").write_bytes(b"x")
    assert keys.aired_file(tmp_path) == tmp_path / "aired.mp4"
    (tmp_path / "aired.webm").write_bytes(b"x")
    assert keys.aired_file(tmp_path) is None  # two finished files: can't tell which aired


def test_length_gap_is_none_when_a_package_is_missing(tmp_path: Path):
    edl = {"fps": "60000/1001", "segments": [{"kind": "file", "path": "{PACKAGE}/x.mp4"}]}
    def resolver(path: str) -> Path:
        raise FileNotFoundError(path)
    assert keys.length_gap(edl, resolver, tmp_path / "aired.mp4") is None
