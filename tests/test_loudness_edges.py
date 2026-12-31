"""A segment whose loudest moment is in its first or last 0.1 s is still at the right peak."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import check_render  # noqa: E402

LAYOUT = {"segments": [{"id": "throw", "kind": "source", "rec_in": 600, "rec_out": 1200}]}


def rows(monkeypatch, inner, whole):
    monkeypatch.setattr(check_render, "loudness", lambda v, a, b: (-18.0, inner if a > 10.05 else whole))
    return check_render.loudness_rows("r.mp4", LAYOUT, {"fps": "60"})[0]


def test_a_peak_at_the_very_edge_counts(monkeypatch):
    assert rows(monkeypatch, -7.1, -6.0) == {"segment": "throw", "kind": "source", "lufs": -18.0, "peak": -6.0, "ok": True}


def test_a_segment_that_is_quiet_all_through_still_fails(monkeypatch):
    row = rows(monkeypatch, -7.1, -7.0)
    assert row["ok"] is False and row["peak"] == -7.1
