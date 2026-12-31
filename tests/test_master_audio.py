"""master_audio.py: every segment (anchors, throws, packages, intro/outro) lands at a -6 dBFS true peak."""
import json
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts/master_audio.py"
SR = 48000


def speech_like(sec, level, rng):
    """Syllable-gated Gaussian noise: a crest factor close to real dialogue."""
    n = int(sec * SR)
    gate = (np.sin(np.arange(n) / SR * 2 * np.pi * 3) > 0).astype(float)
    gate = np.convolve(gate, np.ones(480) / 480, "same")
    return np.clip(rng.standard_normal(n), -6, 6) / 6 * gate * level


def voiced(sec, level):
    """A 150 Hz voice with harmonics, syllable-gated: clips in runs of flat samples, like a hot mic does."""
    t = np.arange(int(sec * SR)) / SR
    gate = np.convolve((np.sin(2 * np.pi * 3 * t) > 0).astype(float), np.ones(480) / 480, "same")
    tone = sum(a * np.sin(2 * np.pi * 150 * k * t + k) for k, a in [(1, 0.6), (2, 0.3), (3, 0.2), (5, 0.1)])
    return tone * gate * level


_SAID = {}


def spoken(sec, level):
    """Real speech (macOS `say`, looped to `sec`) at about `level` peak: RNNoise keeps voices, not the synthetic
    tones above, which it rightly treats as noise."""
    if "x" not in _SAID:
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            aiff, wav = f"{d}/s.aiff", f"{d}/s.wav"
            subprocess.run(["say", "-o", aiff, "Good morning Paly. Today is Friday, and this is the InFocus semester "
                            "recap. From live coverage of the midterm elections to all five days of Spirit Week."],
                           check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-i", aiff, "-ar", str(SR), "-ac", "1", wav], check=True)
            x, _ = sf.read(wav, dtype="float64")
        _SAID["x"] = x / np.abs(x).max()
    x = _SAID["x"]
    n = int(sec * SR)
    return np.tile(x, n // len(x) + 1)[:n] * level


def stereo(x):
    return np.stack([x, x], 1).astype(np.float32)


def true_peak(path):
    err = subprocess.run(["ffmpeg", "-nostats", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    return float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)[-1])


@pytest.fixture(scope="module")
def mastered(tmp_path_factory):
    d = tmp_path_factory.mktemp("show")
    rng = np.random.default_rng(7)
    hot = np.clip(voiced(4, 1.6), -1, 1)                                            # mic gain far too hot: flat tops
    src = np.concatenate([spoken(10, 0.5), spoken(6, 0.05), hot])                  # open, a quiet throw, a hot one
    sf.write(d / "source.wav", stereo(src), SR)
    sf.write(d / "pkg.wav", stereo(speech_like(8, 0.3, rng)), SR)
    t = np.arange(int(4 * SR)) / SR
    sf.write(d / "intro.wav", stereo(0.9 * np.sin(2 * np.pi * 440 * t)), SR)          # music near 0 dBFS
    sf.write(d / "hiss.wav", stereo(10 ** (-70 / 20) * np.sin(2 * np.pi * 440 * t)), SR)
    sf.write(d / "silent_pkg.wav", stereo(10 ** (-75 / 20) * np.sin(2 * np.pi * 300 * t)), SR)
    edl = {"show": "Test Show", "fps": "60000/1001", "source": str(d / "source.wav"),
           "segments": [
               {"id": "intro", "kind": "file", "path": str(d / "intro.wav")},
               {"id": "open", "kind": "source", "in": 0, "out": 599},
               {"id": "throw", "kind": "source", "in": 600, "out": 959},
               {"id": "hot", "kind": "source", "in": 960, "out": 1199},
               {"id": "pkg", "kind": "file", "path": str(d / "pkg.wav"), "audio": "match"},
               {"id": "hiss", "kind": "file", "path": str(d / "hiss.wav")},
               {"id": "silent_pkg", "kind": "file", "path": str(d / "silent_pkg.wav"), "audio": "match"},
           ]}
    (d / "edl.json").write_text(json.dumps(edl))
    run = subprocess.run([sys.executable, str(SCRIPT), str(d)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    levels = {s["id"]: s for s in json.loads((d / "Audio/levels.json").read_text())["segments"]}
    return d, levels, run.stdout


@pytest.mark.parametrize("seg", ["open", "intro"])
def test_anchor_and_music_segments_land_at_minus_6_true_peak(mastered, seg):
    d, levels, _ = mastered
    assert true_peak(d / f"Audio/{seg}.wav") == pytest.approx(-6.0, abs=0.15)
    assert levels[seg]["reached"] is True


def test_quiet_throw_reaches_minus_6_and_matches_the_open(mastered):
    d, levels, _ = mastered                                       # recorded 20 dB under the open
    assert abs(levels["throw"]["lufs"] - levels["open"]["lufs"]) <= 3.0
    assert true_peak(d / "Audio/throw.wav") == pytest.approx(-6.0, abs=0.15)
    assert levels["throw"]["reached"] is True


def test_match_mode_package_ends_at_minus_6_dbfs_true_peak(mastered):
    d, levels, _ = mastered
    assert true_peak(d / "Audio/pkg.wav") == pytest.approx(-6.0, abs=0.15)
    assert levels["pkg"]["reached"] is True


@pytest.mark.parametrize("seg", ["hiss", "silent_pkg"])
def test_near_silent_segment_is_reported_not_boosted_past_6_db(mastered, seg):
    d, levels, out = mastered
    assert levels[seg]["reached"] is False
    assert levels[seg]["lift_db"] <= 6.0
    assert true_peak(d / f"Audio/{seg}.wav") < -40
    assert re.search(rf"{seg}.*can't reach", out)


def test_clipped_anchor_audio_is_declipped_reported_and_still_at_minus_6(mastered):
    d, levels, out = mastered
    assert levels["hot"]["clipped_pct"] > 1.0
    assert levels["hot"]["declipped"] is True
    assert true_peak(d / "Audio/hot.wav") == pytest.approx(-6.0, abs=0.15)
    assert re.search(r"hot.*clipped.*mic gain", out)


def test_flat_tops_are_rebuilt(mastered):
    d, levels, _ = mastered
    x = sf.read(d / "Audio/hot.wav", dtype="float32")[0][:, 0]
    top = np.abs(x) >= 0.999 * np.abs(x).max()
    assert (top[1:] & top[:-1]).mean() * 100 < levels["hot"]["clipped_pct"] / 4


def test_heavy_clipping_is_rebuilt_close_to_the_original():
    """11-18-2026 (second cut): up to 20% of the mic's samples were flat. The declip has to rebuild that well, not
    just remove the flat runs: within 17 dB SNR of the unclipped voice (the old w=20 setting managed 11 dB)."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    clean = voiced(4, 1.0) / 0.45
    clipped = stereo(np.clip(clean, -1, 1))
    assert master_audio.clipped_pct(clipped) > 20
    rebuilt = master_audio.filt(clipped, master_audio.DECLIP)[: len(clean), 0]
    ref = clean[: len(rebuilt)]
    err = ref - (ref @ rebuilt) / (rebuilt @ rebuilt) * rebuilt
    assert 10 * np.log10((ref @ ref) / (err @ err)) >= 17


def test_declipping_in_pieces_gives_the_same_sound_as_in_one_go(monkeypatch):
    """11-18-2026: one pass over each take took 12 minutes of a show with hot mics. Pieces run side by side."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    x = stereo(np.clip(voiced(4.3, 1.0) / 0.8, -1, 1))
    whole = master_audio.filt(x, master_audio.DECLIP)
    lengths, filt = [], master_audio.filt
    monkeypatch.setattr(master_audio, "filt", lambda part, af: lengths.append(len(part)) or filt(part, af))
    pieces = master_audio.declip(x)
    assert len(lengths) == 3 and max(lengths) < len(x)
    assert np.array_equal(pieces, whole)


def test_clean_anchor_audio_is_left_alone(mastered):
    _, levels, _ = mastered
    for seg in ("open", "throw"):
        assert levels[seg]["clipped_pct"] < 0.05
        assert levels[seg]["declipped"] is False


def test_room_noise_is_pulled_down_in_the_pauses_and_speech_kept():
    """12-02-2026: a mic turned up at the board carried rumble and hiss about 36 dB under speech, which the leveller
    then lifted in every pause. Denoising must make the pauses much quieter without touching the speech level."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    rng = np.random.default_rng(3)
    t = np.arange(4 * SR) / SR
    noise = 0.004 * rng.normal(size=len(t)) + 0.004 * np.sin(2 * np.pi * 50 * t)
    voice = spoken(4, 0.3) * (t < 2)                                 # speech, then two seconds of room
    x = stereo(voice + noise)
    y = master_audio.denoise(x)
    assert abs(len(y) - len(x)) <= SR // 100

    def db(a):
        return 10 * np.log10(np.mean(a ** 2) + 1e-12)
    pause = slice(int(2.6 * SR), int(3.9 * SR))
    assert db(y[pause, 0]) <= db(x[pause, 0]) - 10
    speech = slice(int(0.2 * SR), int(1.8 * SR))
    assert abs(db(y[speech, 0]) - db(x[speech, 0])) < 1.5


def test_a_take_with_no_pauses_keeps_its_quiet_speech():
    # Talk throughout, the second half 20 dB louder: denoising must not mistake the quiet half for noise.
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    t = np.arange(6 * SR) / SR
    x = stereo(spoken(6, 0.03) * np.where(t < 3, 1.0, 10.0))
    y = master_audio.denoise(x)

    def db(a):
        return 10 * np.log10(np.mean(a ** 2) + 1e-12)
    quiet = slice(int(0.5 * SR), int(2.5 * SR))
    assert abs(db(y[quiet, 0]) - db(x[quiet, 0])) < 1.5


def test_a_loud_segment_never_asks_for_an_out_of_range_gate():
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    t = np.arange(SR) / SR
    y = master_audio.denoise(stereo(0.5 * np.sin(2 * np.pi * 1000 * t)))
    assert len(y) > 0.99 * SR


def lag_ms(x, y):
    """How far y trails x, in ms (cross-correlation over +-50 ms)."""
    a, b = x[:, 0], y[:, 0]
    n = min(len(a), len(b)) - 4800
    lags = range(-2400, 2401)
    return max(lags, key=lambda k: float(a[2400:n] @ b[2400 + k:n + k])) / SR * 1000


def test_denoising_keeps_the_voice_in_sync():
    """12-04-2026: afftdn delayed its output by 25 ms (arnndn now by 10 ms). The editing agent caught it with the
    render check and wrote a job-only fix; the master itself must come out on time."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    rng = np.random.default_rng(5)
    t = np.arange(4 * SR) / SR
    x = stereo(spoken(4, 0.3) * (t < 2) + 0.003 * rng.normal(size=len(t)))
    y = master_audio.denoise(x)
    assert len(y) == len(x)
    assert abs(lag_ms(x, y)) < 0.5


def test_leveling_keeps_the_voices_natural_rise_and_fall():
    """12-04-2026: a 3:1 compressor with a 5 ms attack, set 10 dB under the levelled speech, squeezed every word to
    the same level and the show sounded unnatural. Words 8 dB apart, a second apart, must stay most of that apart."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    t = np.arange(8 * SR) / SR
    loud = (t % 2) < 1                                              # alternate 1 s words, 8 dB apart
    x = stereo(voiced(8, 0.2) * np.where(loud, 1.0, 10 ** (-8 / 20)))
    y = master_audio.filt(x, master_audio.LEVEL)

    def db(a):
        return 10 * np.log10(np.mean(a ** 2) + 1e-12)
    mid = slice(2 * SR, 6 * SR)
    yl, yq = y[mid][loud[mid], 0], y[mid][~loud[mid], 0]
    assert db(yl) - db(yq) >= 5.5


def test_denoising_keeps_the_voice_bright():
    """12-11-2026: producers heard the anchors as muffled. Denoising must leave the voice's tone alone: its treble
    (2-8 kHz) against its body (300 Hz-1 kHz) within 1.5 dB of the recording's."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    rng = np.random.default_rng(6)
    t = np.arange(4 * SR) / SR
    x = stereo(spoken(4, 0.3) + 0.002 * rng.normal(size=len(t)) + 0.004 * np.sin(2 * np.pi * 60 * t))
    y = master_audio.denoise(x)

    def tilt(a):
        f = np.fft.rfftfreq(len(a), 1 / SR)
        p = np.abs(np.fft.rfft(a)) ** 2
        return 10 * np.log10(p[(f >= 2000) & (f < 8000)].sum() / p[(f >= 300) & (f < 1000)].sum())
    assert abs(tilt(y[:, 0]) - tilt(x[:, 0])) < 1.5


def test_denoising_works_from_any_checkout_folder(tmp_path, monkeypatch):
    """The RNNoise model's path goes into the filtergraph: a folder with ',' ':' or brackets mustn't break it."""
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    odd = tmp_path / "editor, copy [2]:it's"
    odd.mkdir()
    model = odd / "model.rnnn"
    model.write_bytes(Path(master_audio.RNNOISE_MODEL).read_bytes())
    monkeypatch.setattr(master_audio, "RNNOISE_MODEL", str(model))
    x = stereo(spoken(1, 0.3))
    assert len(master_audio.denoise(x)) == len(x)


def test_a_takes_last_moment_is_its_own_sound(monkeypatch):
    sys.path.insert(0, str(SCRIPT.parent))
    import master_audio
    # arnndn fills only part of its last 10 ms frame: the rest was whatever was in memory, sometimes not even a number
    sent = []
    real = master_audio.filt
    monkeypatch.setattr(master_audio, "filt", lambda x, af: sent.append(len(x)) or real(x, af))
    x = (np.random.default_rng(1).normal(0, 0.05, (48000 + 79, 2))).astype(np.float32)
    out = master_audio.denoise(x)
    assert (sent[0] + master_audio.RNNOISE_DELAY) % master_audio.RNNOISE_FRAME == 0
    assert len(out) == len(x) and np.isfinite(out).all()
