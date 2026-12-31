"""master_audio.to_peak: a click where the take is cut never turns the whole take down."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import master_audio as m  # noqa: E402


def tone(level_db, seconds=3):
    t = np.arange(int(m.SR * seconds)) / m.SR
    wave = np.sin(2 * np.pi * 220 * t) * 10 ** (level_db / 20)
    return np.stack([wave, wave], 1).astype(np.float32)


def inner(x):
    edge = int(m.SR * m.EDGE_S)
    return m.true_peak_db(x[edge:-edge])


def test_a_click_at_the_cut_is_held_down_and_the_voice_keeps_its_level():
    x = tone(-6)
    x[-100:-50] = 0.57                                     # about -4.9 dBFS, 2 ms before the end
    out, _, reached = m.to_peak(x, -6.0)
    assert reached and abs(inner(out) + 6) < 0.1
    assert np.abs(out).max() <= 10 ** (-6 / 20) + 1e-4


def test_an_ordinary_take_gets_one_static_gain():
    x = tone(-9)
    out, gain, reached = m.to_peak(x, -6.0)
    assert reached and abs(gain - 3) < 0.1
    np.testing.assert_allclose(out, x * 10 ** (gain / 20), atol=2e-3)
