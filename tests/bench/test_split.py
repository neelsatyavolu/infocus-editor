from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench import split, summary

SHOWS = ([{"date": f"p{i}", "kind": "program", "feedback": 0} for i in range(1)]
         + [{"date": f"m{i}", "kind": "multicam", "feedback": i % 2} for i in range(5)]
         + [{"date": f"g{i}", "kind": "green", "feedback": 2 + i} for i in range(4)])


def test_split_quarter_held_out():
    got = split.split(SHOWS)
    assert len(got["held_out"]) == 3
    assert len(got["dev"]) == 6
    assert sorted(got["held_out"] + got["dev"] + got["rest"]) == sorted(s["date"] for s in SHOWS)


def test_split_covers_each_kind():
    got = split.split(SHOWS)
    kind = {s["date"]: s["kind"] for s in SHOWS}
    for k in ("multicam", "green"):
        assert any(kind[d] == k for d in got["held_out"]), k
        assert any(kind[d] == k for d in got["dev"]), k
    assert "p0" in got["dev"]  # a kind with one show goes to dev, where the work can see it


def test_split_dev_prefers_feedback():
    got = split.split(SHOWS)
    greens = [s["date"] for s in SHOWS if s["kind"] == "green" and s["date"] not in got["held_out"]]
    assert set(greens) <= set(got["dev"])  # the most-discussed shows are worked on


def test_split_is_stable_and_guarded(tmp_path: Path):
    assert split.split(SHOWS) == split.split(SHOWS)
    split.save(split.split(SHOWS), tmp_path / "split.json")
    with pytest.raises(split.SplitError):
        split.save({"held_out": [], "dev": [], "rest": []}, tmp_path / "split.json")
    split.save({"held_out": [], "dev": [], "rest": []}, tmp_path / "split.json", force=True)


def test_summary_hides_held_out_details(tmp_path: Path):
    (tmp_path / "split.json").write_text(json.dumps({"held_out": ["2026-12-04"], "dev": ["2026-12-02"], "rest": []}))
    (tmp_path / "inventory.csv").write_text(
        "date,jobs,versions,fix_rounds,status,aired,video_id,aired_from,hand_edited,cost_usd,run_minutes,error\n"
        "2026-12-02,1,2,1,PUBLISHED,yes,a,editor v2,False,6.69,8.91,\n"
        "2026-12-04,1,2,1,PUBLISHED,yes,b,editor v2,False,3.13,8.24,\n")
    (tmp_path / "feedback.csv").write_text(
        "id,date,source,text,kinds\n2026-12-02/j/0,2026-12-02,fix request,Sumedh too far left,green screen or seating\n"
        "2026-12-04/j/0,2026-12-04,fix request,camera two not centred,green screen or seating\n")
    text = summary.render(tmp_path)
    assert "Sumedh too far left" in text
    assert "camera two not centred" not in text
    assert "2026-12-04" in text  # listed by date only


def _bundle(show: Path, edl: dict, recordings) -> None:
    import io
    import tarfile
    (show / "debug").mkdir(parents=True)
    with tarfile.open(show / "debug" / "j-v1-a.tar.gz", "w:gz") as t:
        for name, obj in (("show/edl.json", edl), ("show/recordings.json", recordings)):
            data = json.dumps(obj).encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


def test_kind_reads_both_recordings_shapes(tmp_path: Path):
    _bundle(tmp_path / "a", {}, [{"kind": "multicam"}])
    _bundle(tmp_path / "b", {}, {"recordings": [{"kind": "program"}]})
    _bundle(tmp_path / "c", {"recomposite": True}, [{"kind": "multicam"}])
    assert [split._kind(tmp_path / x) for x in "abc"] == ["multicam", "program", "green"]


def test_held_out_avoids_shows_with_feedback():
    shows = ([{"date": f"m{i}", "kind": "multicam", "feedback": int(i < 2)} for i in range(5)]
             + [{"date": f"g{i}", "kind": "green", "feedback": int(i > 0)} for i in range(4)])
    got = split.split(shows)
    fb = {s["date"]: s["feedback"] for s in shows}
    assert all(fb[d] == 0 for d in got["held_out"]), got
