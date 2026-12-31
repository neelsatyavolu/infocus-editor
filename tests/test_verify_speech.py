"""verify_render.py rule 13: no take starts or ends in the middle of somebody talking."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import verify_render  # noqa: E402

FPS = 60000 / 1001


def f(seconds):
    return round(seconds * FPS)


def case(tmp_path, takes, runs, kind="program"):
    """takes: (id, in s, out s[, cam]); runs: speech runs in seconds, or None for a recording without analysis."""
    out = tmp_path / "analysis" / "r1"
    out.mkdir(parents=True)
    if runs is not None and kind == "program":
        (out / "analysis.json").write_text(json.dumps({"speech_runs_s": runs}))
    elif runs is not None:
        (out / "multicam.json").write_text(json.dumps(
            {"speech": [{"start": f(a), "end": f(b)} for a, b in runs]}))
    role = "program" if kind == "program" else "M"
    return {"fps": "60000/1001", "recordings": [{"id": "r1", "kind": kind, "files": [
        {"path": "a.mov", "role": role, "offsetFrames": 0}]}],
        "segments": [{"id": t[0], "kind": "source", "recording": "r1", "in": f(t[1]), "out": f(t[2]),
                      "cam": t[3] if len(t) > 3 else "M"} for t in takes]}


def check(tmp_path, *a, **k):
    return verify_render.rule_cut_in_speech(case(tmp_path, *a, **k), str(tmp_path))


def test_an_in_point_inside_a_sentence_fails(tmp_path):
    got = check(tmp_path, [("open", 10.3, 14.5)], [[10.0, 14.0]])
    assert [(x["ruleNumber"], x["rule"], x["segment"]) for x in got] == [(13, "cut_in_speech", "open")]
    assert "in point" in got[0]["detail"] and "0.29 s inside" in got[0]["detail"]


def test_an_out_point_inside_a_sentence_fails(tmp_path):
    got = check(tmp_path, [("open", 9.5, 13.0)], [[10.0, 14.0]])
    assert len(got) == 1 and "out point" in got[0]["detail"]


def test_cuts_in_the_silence_around_speech_pass(tmp_path):
    assert check(tmp_path, [("open", 9.6, 14.3)], [[10.0, 14.0]]) == []


def test_a_splice_in_a_short_pause_passes(tmp_path):
    assert check(tmp_path, [("a", 9.6, 12.07), ("b", 20.1, 24.3)], [[10.0, 12.0], [12.15, 14.0], [20.2, 24.0]]) == []


def test_a_camera_change_between_running_words_is_not_a_cut_in_the_sound(tmp_path):
    takes = [("a", 9.6, 12.0, "M"), ("b", 12.0, 14.3, "L")]
    assert check(tmp_path, takes, [[10.0, 14.0]], kind="multicam") == []


def test_multicam_recordings_are_checked_too(tmp_path):
    assert len(check(tmp_path, [("a", 10.4, 14.3)], [[10.0, 14.0]], kind="multicam")) == 1


def test_a_recording_without_analysis_is_skipped(tmp_path):
    assert check(tmp_path, [("a", 10.4, 14.3)], None) == []
