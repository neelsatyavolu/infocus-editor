from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench import score

FPS = "60000/1001"
INTRO = {"id": "intro", "kind": "file", "path": "{PACKAGE}/03 Intro & Outro/InFocus Intro 2026.mp4"}
OUTRO = {"id": "outro", "kind": "file", "path": "{PACKAGE}/03 Intro & Outro/InFocus Outro 2026.mp4"}
CLAIM = {"brief": {"anchors": ["Sam", "Bill Dang"], "announcements": ["Swim meeting: Monday December 7, pool deck"]}}
LOG = ("2026-12-21 10:00:00.000 INFO    editor.progress: progress: download: x\n"
       "2026-12-21 10:02:00.000 INFO    editor.progress: progress: analyze: x\n"
       "2026-12-21 10:08:00.000 INFO    editor.runner: done\n")


def src(i, o, rec="r1", cam="M", card=None, sid=None):
    s = {"id": sid or f"s{i}", "kind": "source", "recording": rec, "cam": cam, "in": i, "out": o}
    return {**s, "card": card} if card else s


def make_run(tmp_path: Path, segments, *, status="REVIEW", verify=None, overlays=(), completed=None) -> Path:
    run = tmp_path / "run"
    job = run / "jobs" / "2026-12-04-job"
    (job / "show" / "check").mkdir(parents=True)
    (job / "logs").mkdir()
    (job / "logs" / "editor.log").write_text(LOG)
    (job / "show" / "edl.json").write_text(json.dumps({"fps": FPS, "segments": segments, "overlays": list(overlays)}))
    (job / "show" / "check" / "verify.json").write_text(json.dumps(verify or {"pass": True, "loudness": []}))
    (run / "result.json").write_text(json.dumps({"status": status, "elapsed_s": 600, "completed": completed or {
        "checks": {"coversClean": True}, "decisions": [], "needsReview": False}}))
    return run


def editor_key(segments, overlays=()):
    return {"fps": FPS, "segments": segments, "overlays": list(overlays), "intro_end": 100, "outro_start": 9000,
            "origin": "editor v1", "cut_tolerance_frames": 60}


def hand_key(takes):
    return {"fps": FPS, "segments": [{"id": "intro", "kind": "file", "path": "intro"}, *takes,
                                     {"id": "outro", "kind": "file", "path": "outro"}],
            "intro_end": takes[0]["in"], "outro_start": takes[-1]["out"], "origin": "hand edit",
            "cut_tolerance_frames": 15}


def test_thirty_frames_off_is_full_marks_on_an_editor_key_not_a_hand_key(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(130, 2030), src(5030, 8030), OUTRO])
    want = [src(100, 2000), src(5000, 8000)]
    assert score.score_run(run, editor_key([INTRO, *want, OUTRO]), CLAIM)["cuts"] == pytest.approx(40)
    assert score.score_run(run, hand_key(want), CLAIM)["cuts"] < 40


def test_back_to_back_segments_count_as_one_take(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 900), src(900, 2000), src(5000, 8000), OUTRO])
    row = score.score_run(run, hand_key([src(100, 2000), src(5000, 8000)]), CLAIM)
    assert row["cuts"] == pytest.approx(40)


def test_an_extra_take_loses_only_its_share(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 2000), src(3000, 3500), src(5000, 8000), OUTRO])
    row = score.score_run(run, hand_key([src(100, 2000), src(5000, 8000)]), CLAIM)
    assert row["cuts"] == pytest.approx(40 * 2 / 3, abs=0.05)


def test_missing_edl_is_not_airable(tmp_path: Path):
    run = make_run(tmp_path, [])
    (run / "jobs" / "2026-12-04-job" / "show" / "edl.json").unlink()
    row = score.score_run(run, hand_key([src(100, 2000)]), CLAIM)
    assert (row["airable"], row["quality"]) == (False, 0)


def test_a_failed_run_is_not_airable(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 2000), OUTRO], status="FAILED")
    assert score.score_run(run, hand_key([src(100, 2000)]), CLAIM)["airable"] is False


def test_crossing_the_old_intro_is_a_problem(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(50, 2000), OUTRO])
    row = score.score_run(run, editor_key([INTRO, src(100, 2000), OUTRO]), CLAIM)
    assert row["airable"] is False and "crosses" in row["problems"]


def test_cards_scored_against_the_announcements(tmp_path: Path):
    good = {"title": "Swim Meeting", "points": ["Monday, December 7", "On the pool deck"]}
    run = make_run(tmp_path, [INTRO, src(100, 2000, card=good), OUTRO])
    assert score.score_run(run, hand_key([src(100, 2000)]), CLAIM)["cards"] == pytest.approx(40)
    bad = {"title": "Swim Meeting", "points": ["Tuesday, December 9"]}
    run2 = make_run(tmp_path / "b", [INTRO, src(100, 2000, card=bad), OUTRO])
    assert score.score_run(run2, hand_key([src(100, 2000)]), CLAIM)["cards"] < 20


def test_names_match_first_names_and_full_names(tmp_path: Path):
    names = [{"render": {"type": "dual", "name1": "Sam Lee", "name2": "Bill Dang"}}]
    run = make_run(tmp_path, [INTRO, src(100, 2000), OUTRO], overlays=names)
    assert score.score_run(run, hand_key([src(100, 2000)]), CLAIM)["covers"] == pytest.approx(10)


def test_stage_minutes_and_unverified_note(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 2000), OUTRO])
    row = score.score_run(run, {**hand_key([src(100, 2000)]), "verified": False}, CLAIM)
    assert row["stage_minutes"] == {"download": 2.0, "analyze": 6.0}
    assert "key unverified" in row["notes"]
    assert row["minutes"] == pytest.approx(10.0)


def test_scores_an_extracted_debug_bundle(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 2000), OUTRO])
    bundle = tmp_path / "bundle"
    (run / "jobs" / "2026-12-04-job").rename(bundle)
    (bundle / "result.json").write_text(json.dumps({"checks": {"coversClean": True}, "decisions": [],
                                                    "needsReview": False}))
    row = score.score_run(bundle, hand_key([src(100, 2000)]), CLAIM)
    assert row["airable"] is True and row["cuts"] == pytest.approx(40)
