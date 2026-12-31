"""edl_check.py: cut-list mistakes the analysis can already show, before anything renders."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import edl_check  # noqa: E402

SHOTS = {"shots": [{"start": 0, "end": 1043, "cam": "M"}, {"start": 1043, "end": 1454, "cam": "L"},
                   {"start": 1454, "end": 1470, "cam": "FS"}, {"start": 1470, "end": 3000, "cam": "R"}]}


def said(*takes):
    segs = [{"id": f"t{n}", "kind": "source", "in": a, "out": b} for n, (a, b) in enumerate(takes)]
    return [p["detail"] for p in edl_check.camera_slivers({"segments": segs}, SHOTS)]


def test_a_take_one_frame_off_the_switcher_cut_is_named_with_the_right_frame():
    """10-23-2026: 1042 for a cut at 1043, found only after a whole render."""
    early, = said((248, 1000), (1042, 1450))
    assert "t1" in early and "use in 1043" in early
    late, = said((248, 1045))
    assert "use out 1043" in late


def test_takes_on_the_cut_and_flashes_are_fine():
    assert said((248, 1043), (1043, 1454), (1454, 2900)) == []


def test_two_takes_that_meet_just_before_the_cut_both_move():
    # Moving only one of them would open a gap, and turn a live camera change into a cut inside speech.
    problems = said((300, 1042), (1042, 1400))
    assert len(problems) == 1 and "out 1043 for 't0' and in 1043 for 't1'" in problems[0]


def test_two_takes_that_meet_just_after_the_cut_both_move():
    problems = said((300, 1044), (1044, 1400))
    assert len(problems) == 1 and "out 1043 for 't0' and in 1043 for 't1'" in problems[0]


def test_the_take_next_to_it_in_the_show_moves_not_another_with_the_same_frame():
    problems = said((300, 1042), (1042, 1400), (300, 1042))
    assert any("out 1043 for 't0' and in 1043 for 't1'" in p for p in problems)
    assert not any("'t2' and in" in p for p in problems)


def test_a_cut_list_with_something_missing_is_named_not_a_crash(tmp_path):
    import json
    (tmp_path / "f.mov").touch()
    rec = {"id": "r1", "kind": "program", "frames": 9, "files": [{"path": str(tmp_path / "f.mov"), "role": "program", "offsetFrames": 0}]}
    for edl, said_ in [({}, "segments"), ({"segments": [{"id": "intro", "kind": "file"}]}, "path"),
                       ({"segments": [{"id": "a", "kind": "source", "cam": "M", "in": 3}]}, "out"),
                       ({"segments": [], "overlays": [{"id": "dual"}]}, "at")]:
        (tmp_path / "edl.json").write_text(json.dumps({"fps": "60000/1001", "recordings": [rec], **edl}))
        assert any(said_ in p["detail"] for p in edl_check.check(str(tmp_path))), edl


def test_a_switchers_take_needs_no_camera_unless_its_put_on_a_set(tmp_path):
    import json
    (tmp_path / "f.mov").touch()
    rec = {"id": "r1", "kind": "program", "frames": 900, "files": [{"path": str(tmp_path / "f.mov"), "role": "program", "offsetFrames": 0}]}
    edl = {"fps": "60000/1001", "recordings": [rec], "segments": [{"id": "open", "kind": "source", "in": 100, "out": 600}]}
    assert edl_check.structure(edl) == []
    assert "cam" in edl_check.structure({**edl, "recomposite": True})[0]["detail"]
