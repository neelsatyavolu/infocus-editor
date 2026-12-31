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
    early, = said((248, 1042), (1042, 1450))
    assert "t1" in early and "use in 1043" in early
    late, = said((248, 1045))
    assert "use out 1043" in late


def test_takes_on_the_cut_and_flashes_are_fine():
    assert said((248, 1043), (1043, 1454), (1454, 2900)) == []
