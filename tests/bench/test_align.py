from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from bench import align

R = 1000  # envelope rate


def speechy(seconds: float, seed: int) -> np.ndarray:
    """A loudness envelope with syllable-like bursts and pauses."""
    rng = np.random.default_rng(seed)
    n = int(seconds * R)
    bursts = np.repeat(rng.uniform(0, 1, n // 180 + 1) ** 2, 180)[:n]
    env = np.convolve(np.abs(rng.standard_normal(n)) * bursts, np.ones(30) / 30, mode="same")
    return env - env.mean()


def cut(env: np.ndarray, a: float, b: float) -> np.ndarray:
    return env[int(a * R):int(b * R)]


A = speechy(120, 1)
P = speechy(10, 2)


def test_two_cuts_recovered():
    # A cut inside a pause both takes share can't be placed exactly; this one lands where they differ.
    assert np.mean(np.abs(cut(A, 42, 42.15) - cut(A, 72, 72.15))) > 0.05
    aired = np.concatenate([cut(A, 10, 42), cut(A, 72, 102)])
    spans = align.align(aired, {"A": A})
    assert [s.source for s in spans] == ["A", "A"]
    assert spans[0].source_start_s == pytest.approx(10.0, abs=0.1)
    assert spans[1].source_start_s == pytest.approx(72.0, abs=0.1)
    assert spans[0].aired_end_s == pytest.approx(32.0, abs=0.1)
    assert spans[1].aired_start_s == pytest.approx(32.0, abs=0.1)


def test_package_and_unknown():
    noise = speechy(5, 99)
    aired = np.concatenate([cut(P, 0, 8), cut(A, 20, 50), noise])
    spans = align.align(aired, {"A": A, "P": P})
    assert [s.source for s in spans] == ["P", "A", "unknown"]
    assert spans[1].aired_start_s == pytest.approx(8.0, abs=0.1)
    assert spans[2].aired_start_s == pytest.approx(38.0, abs=0.1)
    assert spans[-1].aired_end_s == pytest.approx(43.0, abs=0.01)


def test_level_change_still_matches():
    rng = np.random.default_rng(5)
    piece = cut(A, 30, 60)
    aired = 0.3 * piece + 0.02 * np.std(piece) * rng.standard_normal(len(piece))
    spans = align.align(aired, {"A": A})
    assert [s.source for s in spans] == ["A"]
    assert spans[0].source_start_s == pytest.approx(30.0, abs=0.05)


def test_short_blip_merged():
    aired = np.concatenate([cut(A, 10, 30), cut(P, 2, 2.3), cut(A, 30.3, 50)])
    spans = align.align(aired, {"A": A, "P": P})
    assert [s.source for s in spans] == ["A"]


def test_silence_does_not_break_a_span():
    piece = cut(A, 10, 40).copy()
    piece[12 * R:13 * R] = 0.0  # a second of near silence inside one take
    aired = piece
    src = A.copy()
    src[22 * R:23 * R] = 0.0
    spans = align.align(aired, {"A": src})
    assert [s.source for s in spans] == ["A"]


FIXTURE = Path(os.environ.get("INFOCUS_FIXTURES", Path.home() / "InFocusEditor/fixtures")) / "2026-10-21"
EDIT = FIXTURE / "InFocus Show 10-21-2026 Edit"
PACKAGE = Path(os.environ.get("INFOCUS_PACKAGE")
               or Path.home() / "Downloads/InFocus/Show Resources/InFocus 2026 Package")


@pytest.mark.fixtures
@pytest.mark.skipif(not (EDIT / "InFocus Show 10-21-2026 (preview).mp4").exists(), reason="10-21 fixture missing")
def test_aligns_10_21_preview():
    edl = json.loads((EDIT / "edl.json").read_text())
    fps = Fraction(edl.get("fps", "60000/1001"))
    sources = {"main": align.envelope_of(FIXTURE / "InFocus Show 10-21-2026.mov")}
    for seg in edl["segments"]:
        if seg["kind"] == "file":
            path = Path(seg["path"].replace("{PACKAGE}", str(PACKAGE))).expanduser()
            if not path.exists():
                path = FIXTURE / Path(seg["path"]).name
            if path.exists():
                sources[seg["id"]] = align.envelope_of(path)
    spans = align.align(align.envelope_of(EDIT / "InFocus Show 10-21-2026 (preview).mp4"), sources)
    runs: list[list[int]] = []  # back-to-back source segments play as one continuous stretch
    for seg in (s for s in edl["segments"] if s["kind"] == "source"):
        if runs and runs[-1][1] == seg["in"]:
            runs[-1][1] = seg["out"]
        else:
            runs.append([seg["in"], seg["out"]])
    # Audio finds each take; a cut inside a pause is placed to the frame later, by video (bench.cuts).
    for start, end in runs:
        hit = min((s for s in spans if s.source == "main"),
                  key=lambda s: abs(s.source_start_s * fps - start))
        source_out = hit.source_start_s + (hit.aired_end_s - hit.aired_start_s)
        assert abs(hit.source_start_s * fps - start) <= 60, (start, hit)
        assert abs(source_out * fps - end) <= 60, (end, hit)
    assert any(s.source == "pkg_football" for s in spans)
