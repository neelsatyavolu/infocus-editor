"""foreground.py gets a matte for every second frame and fills in the ones between."""
import io
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import foreground as F  # noqa: E402


def pipe(*levels):
    return io.BytesIO(b"".join(bytes([v]) * (F.W * F.H) for v in levels))


def test_frames_between_get_the_average_of_their_neighbours():
    assert [int(m[0, 0]) for m in F.mattes(pipe(0, 100, 200), 5)] == [0, 50, 100, 150, 200]


def test_an_even_take_holds_its_last_matte():
    assert [int(m[0, 0]) for m in F.mattes(pipe(0, 100), 4)] == [0, 50, 100, 100]


def test_a_matte_stream_that_ends_early_comes_up_short():
    assert len(list(F.mattes(pipe(0, 100), 9))) < 9
