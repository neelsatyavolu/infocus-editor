from __future__ import annotations

from fractions import Fraction

import pytest

from bench import handkey
from bench.align import Span

FPS = Fraction(60000, 1001)


def s(start, end, source, src_start, conf=0.95):
    return Span(start, end, source, src_start, conf)


SPANS = [s(0.0, 13.797, "main", 4.770),  # the switcher's own intro playback
         s(13.797, 95.529, "main", 19.319),
         s(95.529, 104.338, "pkg", 0.0, 1.0),
         s(104.338, 108.0, "unknown", 0.0, 0.0),
         s(108.0, 130.0, "main", 114.05, 0.8),
         s(130.0, 135.0, "main", 137.5)]  # the switcher's outro playback


def test_first_and_last_spans_are_intro_and_outro():
    key = handkey.hand_key(SPANS, FPS, "M")
    assert key["segments"][0]["id"] == "intro" and key["segments"][0]["kind"] == "file"
    assert key["segments"][-1]["id"] == "outro" and key["segments"][-1]["kind"] == "file"


def test_source_segments_in_frames():
    key = handkey.hand_key(SPANS, FPS, "M")
    takes = [x for x in key["segments"] if x["kind"] == "source"]
    assert [(t["in"], t["out"]) for t in takes] == [(1158, 6057), (6836, 8155)]
    assert {t["cam"] for t in takes} == {"M"}
    assert [t["aired_s"] for t in takes] == [pytest.approx(13.797), pytest.approx(108.0)]


def test_kinds_origin_tolerance_and_confidence():
    key = handkey.hand_key(SPANS, FPS, "M")
    kinds = [x["kind"] for x in key["segments"]]
    assert kinds == ["file", "source", "file", "unknown", "source", "file"]
    assert key["segments"][2]["path"] == "pkg"
    assert key["segments"][3]["seconds"] == pytest.approx(3.662)
    assert key["origin"] == "hand edit" and key["cut_tolerance_frames"] == 15
    assert key["min_confidence"] == pytest.approx(0.8)
    assert key["fps"] == "60000/1001"


def test_no_takes_raises():
    with pytest.raises(handkey.KeyError_, match="no take"):
        handkey.hand_key([s(0, 10, "unknown", 0, 0)], FPS, "M")


def test_short_matches_are_not_takes():
    spans = SPANS[:2] + [s(95.529, 96.5, "main", 21.0), s(96.5, 98.0, "unknown", 0, 0)] + SPANS[2:]
    key = handkey.hand_key(spans, FPS, "M")
    takes = [x for x in key["segments"] if x["kind"] == "source"]
    assert [t["in"] for t in takes] == [1158, 6836]
    unknown = [x for x in key["segments"] if x["kind"] == "unknown"]
    assert unknown[0]["seconds"] == pytest.approx(98.0 - 95.529)  # the short match joins its unknown neighbour


def test_three_second_match_is_not_a_take():
    spans = SPANS[:2] + [s(95.529, 98.6, "main", 111.3)] + SPANS[2:]
    takes = [x for x in handkey.hand_key(spans, FPS, "M")["segments"] if x["kind"] == "source"]
    assert len(takes) == 2


def test_old_intro_and_outro_bounds_come_from_the_matched_bookends():
    key = handkey.hand_key(SPANS, FPS, "M")
    # the intro played from the recording at 4.770 s for 13.797 s; the outro from 137.5 s
    assert key["intro_end"] == round((4.770 + 13.797) * FPS)
    assert key["outro_start"] == round(137.5 * FPS)


def test_bookends_that_match_nothing_fall_back_to_the_takes():
    spans = [s(0.0, 13.797, "unknown", 0.0, 0.0), *SPANS[1:-1], s(130.0, 135.0, "unknown", 0.0, 0.0)]
    key = handkey.hand_key(spans, FPS, "M")
    assert (key["intro_end"], key["outro_start"]) == (1158, 8155)
