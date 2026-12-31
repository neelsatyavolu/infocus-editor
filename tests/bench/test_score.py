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
    run = make_run(tmp_path, [INTRO, src(30, 2000), OUTRO])  # 70 frames early: past the key's 60-frame tolerance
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


def test_a_link_matches_with_or_without_its_scheme():
    card = {"title": "Scholarships", "points": ["bit.ly/palyscholarships"]}
    assert score.card_score(card, "Find them at https://bit.ly/palyscholarships.") == pytest.approx(1.0)


def test_a_nickname_matches_the_full_first_name():
    assert score._is_anchor("Cecilia De Guzzi Cassago", ["Om", "Ceci"])
    assert not score._is_anchor("Cecil Brown", ["Om", "Cecilia"])


def test_a_frame_or_two_before_the_old_intro_is_not_crossing(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(99, 2000), OUTRO])
    row = score.score_run(run, editor_key([INTRO, src(100, 2000), OUTRO]), CLAIM)
    assert "crosses" not in row["problems"]


def _recs(path: Path, pairs):
    path.write_text(json.dumps({"recordings": [{"id": rid, "files": [{"path": f"/x/src/{f}"}]} for rid, f in pairs]}))


def test_recordings_are_matched_by_file_not_by_id(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 2000, rec="r1"), src(5000, 8000, rec="r2"), OUTRO])
    _recs(run / "jobs" / "2026-12-04-job" / "show" / "recordings.json", [("r1", "01.mov"), ("r2", "02.mov")])
    key = {**hand_key([src(100, 2000, rec="r2"), src(5000, 8000, rec="r1")]), "intro_recording": "r2",
           "recordings": [{"id": "r1", "files": [{"path": "/old/src/02.mov"}]}, {"id": "r2", "files": [{"path": "/old/src/01.mov"}]}]}
    row = score.score_run(run, key, CLAIM)
    assert row["cuts"] == pytest.approx(40) and row["airable"] is True


def test_an_editor_key_bound_allows_its_own_cut_tolerance(tmp_path: Path):
    run = make_run(tmp_path, [INTRO, src(100, 9011), OUTRO])
    row = score.score_run(run, editor_key([INTRO, src(100, 9000), OUTRO]), CLAIM)
    assert "crosses" not in row["problems"]


def test_words_that_start_like_a_month_are_not_dates():
    assert score.facts("Maybe come by and decorate a mask, it's mayhem") == set()
    assert score.facts("May 3rd, Sept 9 and December") == {"may", "3", "sep", "9", "dec"}


def test_a_spoken_link_matches_the_written_one():
    card = {"title": "Tickets", "points": ["palytheatre.com/tickets"]}
    assert score.card_score(card, "Tickets at palytheatre.com slash tickets.") == 1.0
    assert score.facts("go to bit.ly slash palyscholarships") == {"bit.ly/palyscholarships"}


def _src(rec: str, a: int, b: int) -> dict:
    return {"kind": "source", "recording": rec, "in": a, "out": b}


def test_a_short_quiet_gap_between_takes_counts_as_one_take():
    quiet = score.quiet_gaps({"r1": [(0.0, 129.0), (132.5, 140.0)]}, "60000/1001")
    joined = score.takes([_src("r1", 2000, 7820), _src("r1", 7920, 9000)], quiet)
    assert joined == [{"recording": "r1", "in": 2000, "out": 9000}]


def test_a_gap_with_speech_in_it_stays_a_cut():
    quiet = score.quiet_gaps({"r1": [(0.0, 131.0), (132.5, 140.0)]}, "60000/1001")
    assert len(score.takes([_src("r1", 2000, 7820), _src("r1", 7920, 9000)], quiet)) == 2


def test_a_long_gap_or_no_transcript_stays_a_cut():
    quiet = score.quiet_gaps({"r1": [(0.0, 10.0), (200.0, 210.0)]}, "60000/1001")
    assert len(score.takes([_src("r1", 2000, 7820), _src("r1", 8000, 9000)], quiet)) == 2
    assert len(score.takes([_src("r2", 2000, 7820), _src("r2", 7920, 9000)], quiet)) == 2


def test_a_time_on_the_hour_matches_with_or_without_its_minutes():
    card = {"title": "Candlelit Concert", "points": ["Today, 7–9 PM"]}
    assert score.card_score(card, "The event is today from 7:00 to 9:00 p.m.") == 1.0
    assert score.facts("doors at 7:30") == {"7:30"}


def test_today_and_tomorrow_written_as_dates_are_not_invented():
    known = score.date_facts("InFocus Show 10-30-2026")
    assert known >= {"oct", "30", "fri", "31", "sat"}
    card = {"title": "Candlelit Concert", "points": ["Friday, Oct 30, 7–9 PM"]}
    assert score.card_score(card, "The event is today from 7:00 to 9:00 p.m.", known) == 1.0
    assert score.card_score(card, "The event is today from 7:00 to 9:00 p.m.") == pytest.approx(0.7)


@pytest.mark.parametrize("text, want", [
    ("3:30pm", {"3:30"}), ("3:30 PM", {"3:30"}), ("3pm", {"3"}), ("7 p.m.", {"7"}),
    ("Thurs, Oct 22", {"thu", "oct", "22"}), ("Wed", {"wed"}), ("Tues.", {"tue"}),
    ("10/21", {"oct", "21"}), ("example.org", {"example.org"}),
    ("www.example.com/x", {"example.com/x"}), ("https://www.example.com/x", {"example.com/x"}),
])
def test_common_time_day_date_and_link_formats(text, want):
    assert score.facts(text) == want


def test_a_run_recording_missing_from_the_key_never_takes_a_key_id():
    key = [{"id": "r1", "files": [{"path": "src/02.mov"}]}, {"id": "r2", "files": [{"path": "src/01.mov"}]}]
    run = [{"id": "r1", "files": [{"path": "src/01.mov"}, {"path": "src/02.mov"}]}]
    mapping = score.recording_map(run, key)
    assert mapping["r1"] not in {"r1", "r2"}


def test_files_joined_in_another_order_are_a_different_recording():
    key = [{"id": "r1", "files": [{"path": "src/01.mov"}, {"path": "src/03.mov"}, {"path": "src/02.mov"}]}]
    run = [{"id": "r1", "files": [{"path": "src/01.mov"}, {"path": "src/02.mov"}, {"path": "src/03.mov"}]}]
    assert score.recording_map(run, key)["r1"] != "r1"


def test_cameras_listed_in_another_order_are_the_same_recording():
    """12-09-2026: the key was made with L and R the other way round, so its cameras are listed M, R, L."""
    def multicam(*order):
        return [{"id": "r1", "kind": "multicam", "files": [{"path": f"src/{n}.mov", "role": r} for n, r in order]}]
    run, key = multicam(("03", "M"), ("02", "L"), ("01", "R")), multicam(("03", "M"), ("01", "R"), ("02", "L"))
    assert score.recording_map(run, key) == {"r1": "r1"}


def test_a_two_letter_anchor_is_not_a_prefix_of_any_name():
    assert score._is_anchor("Om Rajan", ["Om"])
    assert score._is_anchor("Om", ["Om"])
    assert not score._is_anchor("Omar Diaz", ["Om"])
    assert score._is_anchor("Cecilia Cassago", ["Ceci"])


def test_a_key_without_a_recording_list_keeps_the_runs_ids():
    assert score.recording_map([{"id": "r1", "files": [{"path": "src/01.mov"}]}], []) == {"r1": "r1"}


def test_a_hand_key_take_with_no_recording_joins_pauses_like_the_run():
    quiet = score.quiet_gaps({"r1": [(0.0, 129.0), (132.5, 140.0)]}, "60000/1001")
    assert len(score.takes([_src(None, 2000, 7820), _src(None, 7920, 9000)], quiet)) == 1
