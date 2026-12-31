from __future__ import annotations

from datetime import datetime, timezone

from bench.inventory import build_records, to_rows


def job(id: str, date: str = "2026-11-18", **kw) -> dict:
    base = {
        "id": id, "showDate": date, "status": "REVIEW", "version": 1, "sourcePaths": ["Shows/a.mov"],
        "outputNasPath": f"Package Storage/Shows/{date}/{id}.mp4", "conversation": None, "checks": None,
        "costUsd": 1.5, "error": None, "note": None, "claimedAt": None, "finishedAt": None,
        "createdAt": datetime(2026, 11, 18, 9, tzinfo=timezone.utc),
    }
    return {**base, **kw}


def publication(date: str, nas_path: str, video_id: str | None = "yt123") -> dict:
    return {"showDate": date, "nasPath": nas_path, "videoId": video_id, "status": "PUBLISHED"}


def test_aired_job_is_the_published_one():
    old = job("old", version=3)
    new = job("new", createdAt=datetime(2026, 11, 18, 11, tzinfo=timezone.utc))
    [rec] = build_records([old, new], [publication("2026-11-18", old["outputNasPath"])], set())
    assert rec.aired_job_id == "old"
    [row] = to_rows([rec])
    assert row.aired_from == "editor v3"
    assert row.aired == "yes"


def test_hand_edit_when_marked_manual():
    j = job("a")
    [rec] = build_records([j], [publication("2026-11-18", j["outputNasPath"])], {"2026-11-18"})
    assert rec.hand_edited is True
    assert to_rows([rec])[0].aired_from == "hand edit"


def test_hand_edit_when_published_file_is_not_an_editor_output():
    [rec] = build_records([job("a")], [publication("2026-11-18", "Package Storage/Shows/2026-11-18/resolve.mp4")], set())
    assert rec.hand_edited is True
    assert rec.aired_job_id is None
    assert to_rows([rec])[0].aired_from == "hand edit"


def test_not_aired_without_publication():
    [row] = to_rows(build_records([job("a")], [], set()))
    assert (row.aired, row.aired_from) == ("no", "none")


def test_not_aired_without_video_id():
    j = job("a")
    [row] = to_rows(build_records([j], [publication("2026-11-18", j["outputNasPath"], video_id=None)], set()))
    assert (row.aired, row.aired_from) == ("no", "none")


def test_fix_rounds_count_producer_messages():
    convo = [{"from": "producer", "text": "x"}] * 3 + [{"from": "editor", "text": "y"}] * 2
    [row] = to_rows(build_records([job("a", conversation=convo)], [], set()))
    assert row.fix_rounds == 3


def test_run_minutes():
    j = job("a", claimedAt=datetime(2026, 11, 18, 10, tzinfo=timezone.utc),
            finishedAt=datetime(2026, 11, 18, 10, 12, 30, tzinfo=timezone.utc))
    assert to_rows(build_records([j], [], set()))[0].run_minutes == 12.5
    assert to_rows(build_records([job("b")], [], set()))[0].run_minutes is None


def test_recording_paths_union_in_order():
    a = job("a", sourcePaths=["a.mov"])
    b = job("b", sourcePaths=["a.mov", "b.mov"], createdAt=datetime(2026, 11, 18, 12, tzinfo=timezone.utc))
    [rec] = build_records([a, b], [], set())
    assert rec.recording_paths == ("a.mov", "b.mov")


def test_recording_paths_from_portal_path_role_objects():
    a = job("a", sourcePaths=[{"path": "Shows/C.mov", "role": "M"}, {"path": "Shows/L.mov", "role": "L"}])
    b = job("b", sourcePaths=[{"path": "Shows/C.mov", "role": "M"}],
            createdAt=datetime(2026, 11, 18, 12, tzinfo=timezone.utc))
    [rec] = build_records([a, b], [], set())
    assert rec.recording_paths == ("Shows/C.mov", "Shows/L.mov")


def test_dates_sorted_and_hand_edit_without_jobs():
    recs = build_records([job("a", date="2026-11-20"), job("b", date="2026-11-18")],
                         [publication("2026-12-11", "Package Storage/Shows/2026-12-11/hand.mp4")], {"2026-12-11"})
    assert [r.date for r in recs] == ["2026-11-18", "2026-11-20", "2026-12-11"]
    assert recs[-1].hand_edited and recs[-1].jobs == ()
