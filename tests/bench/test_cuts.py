from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from bench import align, cuts


def frames(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).uniform(0, 255, (n, 9, 16))


def test_best_split_takes_the_best_prefix():
    gain = np.array([1.0, 1.0, 0.5, -1.0, -1.0])
    assert cuts.best_split(gain) == 3


def test_split_frames_finds_the_cut_frame():
    left, right = frames(40, 1), frames(40, 2)
    aired = np.concatenate([left[:17], right[17:]])
    assert cuts.split_frames(aired, left, right) == 17


def test_split_frames_ignores_grading_differences():
    left, right = frames(40, 1), frames(40, 2)
    aired = 0.7 * np.concatenate([left[:25], right[25:]]) + 20
    assert cuts.split_frames(aired, left, right) == 25


def test_split_frames_against_unknown_side():
    left = frames(30, 3)
    aired = np.concatenate([left[:12], frames(18, 4)])
    assert cuts.split_frames(aired, left, None) == 12


FIXTURE = Path(os.environ.get("INFOCUS_FIXTURES", Path.home() / "InFocusEditor/fixtures")) / "2026-10-21"
EDIT = FIXTURE / "InFocus Show 10-21-2026 Edit"
PREVIEW = EDIT / "InFocus Show 10-21-2026 (preview).mp4"


@pytest.mark.fixtures
@pytest.mark.skipif(not PREVIEW.exists(), reason="10-21 fixture missing")
def test_refined_cuts_match_the_10_21_edit_to_6_frames():
    edl = json.loads((EDIT / "edl.json").read_text())
    fps = Fraction(edl["fps"])
    source = FIXTURE / "InFocus Show 10-21-2026.mov"
    files = {"main": source, "pkg_football": FIXTURE / "Footballic-9.mp4"}
    spans = align.align(align.envelope_of(PREVIEW), {n: align.envelope_of(p) for n, p in files.items()})
    spans = cuts.refine(PREVIEW, spans, files)
    runs: list[list[int]] = []
    for seg in (s for s in edl["segments"] if s["kind"] == "source"):
        if runs and runs[-1][1] == seg["in"]:
            runs[-1][1] = seg["out"]
        else:
            runs.append([seg["in"], seg["out"]])
    for start, end in runs:
        hit = min((s for s in spans if s.source == "main"), key=lambda s: abs(s.source_start_s * fps - start))
        source_out = hit.source_start_s + (hit.aired_end_s - hit.aired_start_s)
        assert abs(hit.source_start_s * fps - start) <= 6, (start, hit)
        assert abs(source_out * fps - end) <= 6, (end, hit)
