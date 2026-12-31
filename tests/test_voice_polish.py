"""voice_polish.py: bad mics are brought to a natural tone, harsh sounds and thumps are held, good takes are left alone."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / ".claude/skills/infocus-show/scripts"))
import voice_polish  # noqa: E402

SR = 48000


def shaped(seconds, seed=0, tilt=None):
    """Speech-shaped noise in syllables: the long-term balance of natural speech, `tilt(hz)` dB off it."""
    n = seconds * SR
    hz = np.fft.rfftfreq(n, 1 / SR)
    db = np.interp(np.log(np.maximum(hz, 20)), np.log([60, 113, 219, 424, 849, 1732, 3536, 6708, 12000]),
                   [-45, -27, -30, -30, -33, -42.6, -51.5, -61.5, -72])      # the middle of each of BANDS
    if tilt:
        db = db + tilt(hz)
    spec = np.fft.rfft(np.random.default_rng(seed).normal(size=n)) * 10 ** (db / 20)
    x = np.fft.irfft(spec, n)
    x *= 0.55 + 0.45 * np.sin(2 * np.pi * 3 * np.arange(n) / SR)
    x *= 0.1 / np.sqrt((x ** 2).mean())
    return np.repeat(x[:, None], 2, axis=1).astype(np.float32)


def off(x):
    """How far outside natural speech's range the worst band is, in dB."""
    return max(max(lo - v, v - hi, 0) for v, (_, (lo, hi), _) in zip(voice_polish.balance(x), voice_polish.BANDS))


def level(x, lo, hi, at=slice(None)):
    return float(20 * np.log10(np.sqrt((voice_polish._band(x, (lo, hi))[at] ** 2).mean()) + 1e-9))


def test_a_good_mic_is_left_alone():
    x = shaped(6)
    assert off(x) == 0
    y, notes = voice_polish.polish(x)
    assert np.abs(y - x).max() < 1e-4
    assert notes == {"tone_db": [0.0] * 5, "ess_db": 0.0, "thump_db": 0.0}


@pytest.mark.parametrize("tilt", [
    pytest.param(lambda hz: np.where(hz > 2500, -7.0, 0), id="muffled"),
    pytest.param(lambda hz: np.where(hz > 2500, 5.0, 0), id="sharp"),
    pytest.param(lambda hz: np.where(hz < 320, 9.0, 0), id="boomy"),
    pytest.param(lambda hz: np.where(hz < 320, -7.0, 0), id="thin")])
def test_an_off_tone_mic_is_brought_into_natural_range(tilt):
    x = shaped(6, tilt=tilt)
    before = off(x)
    y, _ = voice_polish.polish(x)
    assert before > 1
    assert off(y) < min(0.8, before / 2)


def test_a_change_of_tone_has_its_limits():
    x = shaped(6, tilt=lambda hz: np.where(hz > 5000, -40.0, 0))    # nothing up there but hiss: don't dig for it
    _, moves = voice_polish.tone(x)
    assert max(moves) == voice_polish.BANDS[-1][2]


def test_a_harsh_s_is_held_and_the_words_round_it_are_not():
    x = shaped(6)
    burst = voice_polish._band(np.random.default_rng(3).normal(0, 1, x.shape).astype(np.float32), (5500, 9000))
    at = slice(3 * SR, 3 * SR + SR // 8)
    x[at] += burst[at] / np.sqrt((burst ** 2).mean()) * 0.12
    y, ess, _ = voice_polish.calm(x)
    assert ess > 3
    assert level(x, 5000, 10000, at) - level(y, 5000, 10000, at) > 3
    assert abs(level(x, 300, 3000, at) - level(y, 300, 3000, at)) < 0.3
    away = slice(4 * SR, 5 * SR)
    assert np.abs(y[away] - x[away]).max() < 1e-4


def test_a_thump_on_the_desk_is_taken_down():
    x = shaped(6)
    t = np.arange(SR // 5) / SR
    x[2 * SR:2 * SR + len(t)] += (0.7 * np.sin(2 * np.pi * 55 * t) * np.exp(-t * 18))[:, None].astype(np.float32)
    at = slice(2 * SR, 2 * SR + SR // 8)
    y, _, thump = voice_polish.calm(x)
    assert thump > 8
    assert level(x, 30, 90, at) - level(y, 30, 90, at) > 8
    assert abs(level(x, 300, 3000, at) - level(y, 300, 3000, at)) < 0.5


def test_the_voice_stays_in_sync_and_the_same_length():
    x = shaped(3, tilt=lambda hz: np.where(hz > 2500, -8.0, 0))
    y, _ = voice_polish.polish(x)
    assert y.shape == x.shape and y.dtype == np.float32
    a, b = x[SR:2 * SR, 0], y[SR:2 * SR, 0]
    lag = np.argmax(np.correlate(b, a[200:-200], "valid")) - 200
    assert lag == 0


def test_a_dead_channel_is_filled_from_the_other():
    x = shaped(2)
    x[:, 1] = 0
    y, wrong = voice_polish.live(x)
    assert wrong == "channel 2 is dead"
    assert np.array_equal(y[:, 0], y[:, 1]) and np.array_equal(y[:, 0], x[:, 0])


def test_a_mic_used_only_for_a_moment_isnt_dead():
    x = shaped(20)
    x[:, 1] = 0
    x[SR * 5:SR * 6, 1] = 0.3 * shaped(1, seed=3)[:, 0]     # and set low
    y, wrong = voice_polish.live(x)
    assert y is x and wrong == ""


def test_a_channel_wired_backwards_is_turned_round():
    x = shaped(2) * np.float32([1, -0.9])
    y, wrong = voice_polish.live(x)
    assert wrong == "channel 2 is wired backwards"
    assert np.abs(y.mean(axis=1)).max() > 0.5 * np.abs(x[:, 0]).max()


def test_two_good_channels_silence_and_nothing_are_left_as_they_are():
    for x in (shaped(1), np.zeros((SR, 2), np.float32), np.zeros((0, 2), np.float32)):
        y, wrong = voice_polish.live(x)
        assert y is x and wrong == ""
    y, notes = voice_polish.polish(np.zeros((SR, 2), np.float32))
    assert not y.any() and np.isfinite(notes["ess_db"])


def test_a_thump_at_the_end_doesnt_touch_the_start():
    x = shaped(4)
    t = np.arange(4 * SR) / SR
    x += (0.004 * np.sin(2 * np.pi * 50 * t))[:, None].astype(np.float32)
    n = SR // 20
    x[-n:] += (0.7 * np.sin(2 * np.pi * 55 * t[:n]))[:, None].astype(np.float32)
    y, _, thump = voice_polish.calm(x)
    assert thump > 8
    assert np.abs(y[:SR // 10] - x[:SR // 10]).max() < 1e-3


def test_a_thump_on_a_dead_channel_doesnt_make_it_live():
    x = shaped(2)
    x[:, 1] = 0
    x[SR:SR + SR // 20, 1] = 0.3 * np.sin(2 * np.pi * 70 * np.arange(SR // 20) / SR)
    assert voice_polish.live(x)[1] == "channel 2 is dead"
