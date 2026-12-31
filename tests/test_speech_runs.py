"""Speech runs decide where a cut may land, so speech that isn't found lets a cut into the middle of a word."""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import analyze  # noqa: E402

SR = 16000


def runs(tmp_path, x):
    sf.write(tmp_path / "a.wav", x, SR)
    return analyze.speech_runs(str(tmp_path / "a.wav"))


def test_steady_speech_between_muted_gaps_is_found(tmp_path):
    x = np.zeros(20 * SR)
    x[5 * SR:7 * SR] = np.random.default_rng(1).normal(0, 0.1, 2 * SR)
    (a, b), = runs(tmp_path, x)
    assert abs(a - 5) < 0.11 and abs(b - 7) < 0.11


def test_room_noise_after_a_muted_stretch_isnt_speech(tmp_path):
    rng = np.random.default_rng(2)
    x = np.r_[np.zeros(10 * SR), rng.normal(0, 0.002, 10 * SR)]
    x[14 * SR:16 * SR] += rng.normal(0, 0.1, 2 * SR)
    (a, b), = runs(tmp_path, x)
    assert abs(a - 14) < 0.11 and abs(b - 16) < 0.11


def test_only_room_noise_after_a_muted_stretch_is_no_speech(tmp_path):
    x = np.r_[np.zeros(10 * SR), np.random.default_rng(3).normal(0, 0.002, 10 * SR)]
    assert runs(tmp_path, x) == []
