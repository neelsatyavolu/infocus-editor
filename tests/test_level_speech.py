"""A take with sharp peaks still reaches the loudness the checks ask for (10-23-2026)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import master_audio as m  # noqa: E402


def speech(peaky):
    rng, n = np.random.default_rng(1), 10 * m.SR
    t = np.arange(n) / m.SR
    x = 0.05 * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)) + rng.normal(0, 0.003, n)
    if peaky:
        for at in range(0, n - 400, m.SR // 5):
            x[at:at + 400] += 0.35 * np.hanning(400) * np.sin(2 * np.pi * 500 * t[:400])
    return np.stack([x, x], 1).astype(np.float32)


def test_a_peaky_take_reaches_the_floor_and_a_plain_one_keeps_its_first_trim():
    raw = speech(True)
    x, trim = m.level_speech(raw, -16.0, -6.0)
    assert m.loudness(x) >= -17.6
    assert m.true_peak_db(x) <= -5.8
    plain, _ = m.level_speech(speech(False), -16.0, -6.0)
    assert abs(m.loudness(plain) + 16.0) <= 1.5


def test_silence_is_left_alone():
    _, trim = m.level_speech(np.zeros((m.SR * 4, 2), np.float32), -16.0, -6.0)
    assert trim == 0.0
