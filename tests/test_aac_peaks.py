"""AAC puts some peaks back above the ceiling (10-23-2026: -5.1 for -6): build_ffmpeg.py softens just those moments."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import build_ffmpeg as b  # noqa: E402

CEILING = 10 ** (-6 / 20)


def bursts():
    """Noise bursts clipped hard at -6 dBFS, over quiet noise: what the encoder rounds up most."""
    rng = np.random.default_rng(4)
    x = rng.normal(0, 0.02, (48000 * 6, 2))
    for at in range(24000, len(x) - 24000, 48000):
        x[at:at + 600] = np.clip(rng.normal(0, 1.5, (600, 2)), -1, 1) * CEILING
    return x.astype(np.float32)


def peak_after_aac(wav, tmp_path):
    out = tmp_path / "check.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), *b.AAC, str(out)], check=True)
    return b.true_peak_db(b.decode(str(out)))


def test_the_encoded_sound_stays_at_the_ceiling(tmp_path):
    wav = tmp_path / "mix.wav"
    x = bursts()
    sf.write(wav, x, 48000, subtype="PCM_24")
    assert peak_after_aac(wav, tmp_path) > -6 + b.AAC_OVER_DB          # the problem is there to begin with
    b.settle_peaks(str(wav), -6.0)
    assert peak_after_aac(wav, tmp_path) <= -6 + b.AAC_OVER_DB + 0.05
    y, _ = sf.read(wav, dtype="float32")
    assert len(y) == len(x)
    quiet = slice(2000, 20000)                                       # away from the bursts nothing changes
    assert np.allclose(y[quiet], x[quiet], atol=1e-5)
    assert b.true_peak_db(y) > -8


def test_sound_that_encodes_clean_is_left_alone(tmp_path):
    wav = tmp_path / "mix.wav"
    t = np.arange(48000 * 2) / 48000
    sf.write(wav, np.stack([0.3 * np.sin(2 * np.pi * 300 * t)] * 2, 1), 48000, subtype="PCM_24")
    before = wav.read_bytes()
    b.settle_peaks(str(wav), -6.0)
    assert wav.read_bytes() == before
