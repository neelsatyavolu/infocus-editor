"""Answer keys for hand-edited shows, from the aligned and cut-refined spans of the aired file.

Every show opens with an intro and closes with an outro, and the aligner often matches those to the switcher
recording's own intro and outro playback (same music), so the first and last spans are always the intro and
outro. Hand keys carry no cards or overlay counts: the bench scores cards against the brief and covers by
`coversClean`. A producer chose these cuts, so they're scored strictly (15 frames).
"""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from bench.align import Span

HAND_TOLERANCE_FRAMES = 15
MIN_TAKE_S = 4.0  # shorter recording matches were all chance (intro music under a package, zero-length hits)


class KeyError_(Exception):
    pass


def _frames(seconds: float, fps: Fraction) -> int:
    return round(Fraction(seconds) * fps)


def _segment(span: Span, n: int, fps: Fraction, cam: str) -> dict[str, Any]:
    length = span.aired_end_s - span.aired_start_s
    if span.source == "unknown":
        return {"id": f"unknown_{n}", "kind": "unknown", "seconds": round(length, 3)}
    if span.source != "main":
        return {"id": f"file_{n}", "kind": "file", "path": span.source, "confidence": round(span.confidence, 3)}
    return {"id": f"take_{n}", "kind": "source", "cam": cam, "in": _frames(span.source_start_s, fps),
            "out": _frames(span.source_start_s + length, fps), "confidence": round(span.confidence, 3),
            "aired_s": round(span.aired_start_s, 3)}


def _bookend(span: Span, role: str) -> dict[str, Any]:
    out = {"id": role, "kind": "file", "path": role, "seconds": round(span.aired_end_s - span.aired_start_s, 3)}
    if span.source not in ("unknown",):
        out["matched"] = span.source
    return out


def _old_bound(span: Span, fps: Fraction, end: bool, fallback: int) -> int:
    """Where the recording's own intro ends (or outro starts), when the aired bookend matched its playback in the
    recording; else the first take's in (or the last take's out)."""
    if span.source != "main":
        return fallback
    return _frames(span.source_start_s + (span.aired_end_s - span.aired_start_s if end else 0.0), fps)


def _drop_short_takes(spans: list[Span]) -> list[Span]:
    """Recording matches under MIN_TAKE_S become unknown, joined with unknown neighbours."""
    out: list[Span] = []
    for sp in spans:
        if sp.source == "main" and sp.aired_end_s - sp.aired_start_s < MIN_TAKE_S:
            sp = Span(sp.aired_start_s, sp.aired_end_s, "unknown", 0.0, 0.0)
        if out and sp.source == "unknown" and out[-1].source == "unknown":
            sp = Span(out.pop().aired_start_s, sp.aired_end_s, "unknown", 0.0, 0.0)
        out.append(sp)
    return out


def hand_key(spans: list[Span], fps: Fraction, cam: str) -> dict[str, Any]:
    """Spans name the recording `main`; anything else matched is a file (a package) by its name."""
    spans = [spans[0], *_drop_short_takes(spans[1:-1]), spans[-1]] if len(spans) >= 3 else spans
    if len(spans) < 3 or not any(s.source == "main" for s in spans[1:-1]):
        raise KeyError_("no take of the recording between the intro and the outro")
    middle = [_segment(s, n, fps, cam) for n, s in enumerate(spans[1:-1], start=1)]
    takes = [m for m in middle if m["kind"] == "source"]
    return {"fps": f"{fps.numerator}/{fps.denominator}",
            "segments": [_bookend(spans[0], "intro"), *middle, _bookend(spans[-1], "outro")],
            "intro_end": _old_bound(spans[0], fps, end=True, fallback=takes[0]["in"]),
            "outro_start": _old_bound(spans[-1], fps, end=False, fallback=takes[-1]["out"]), "origin": "hand edit",
            "cut_tolerance_frames": HAND_TOLERANCE_FRAMES,
            "min_confidence": min(t["confidence"] for t in takes)}
