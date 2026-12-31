"""Feeds whose mic was dead (docs/multicam.md): who reads, what is listened to, and where speech is."""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import analyze  # noqa: E402
import analyze_cameras as ac  # noqa: E402
import verify_render as v  # noqa: E402


def test_the_program_feed_can_be_the_one_to_listen_to():
    files = [{"path": "/p.mov", "role": "program", "offsetFrames": 7}, {"path": "/m.mov", "role": "M", "offsetFrames": 0}]
    cams = {"M": {"path": "/m.mov", "offsetFrames": 0}}
    assert ac.heard_file({"files": files, "sound": "program"}, cams) == {"path": "/p.mov", "offsetFrames": 7}
    assert ac.heard_file({"files": files}, cams) is cams["M"]


def test_a_dead_side_mic_never_names_the_reader(tmp_path, monkeypatch):
    for name, level in (("L", 1e-5), ("R", 0.1)):
        sf.write(tmp_path / f"{name}.wav", np.random.default_rng(1).normal(0, level, 48000 * 2), 48000)
    cams = {k: {"path": str(tmp_path / f"{k}.wav"), "offsetFrames": 0} for k in ("L", "R")}
    loud = ac.feed_loudness(cams, 0, 60, 59.94)
    assert loud["L"] is None and loud["R"] > -30
    assert ac.reader({}, loud)[0] is None


def test_muted_stretches_dont_turn_the_room_into_speech(tmp_path):
    rng = np.random.default_rng(2)
    room = rng.normal(0, 0.001, 16000 * 20)
    room[16000 * 5:16000 * 7] += rng.normal(0, 0.1, 16000 * 2)
    room[16000 * 12:16000 * 16] = 0                              # muted at the board
    sf.write(tmp_path / "a.wav", room, 16000)
    (a, b), = analyze.speech_runs(str(tmp_path / "a.wav"))
    assert abs(a - 5) < 0.2 and abs(b - 7) < 0.2


def test_hiss_from_a_dead_mic_isnt_a_sync_failure(monkeypatch):
    rng, sr = np.random.default_rng(3), v.SYNC_SR
    monkeypatch.setattr(v, "probe", lambda p: {"streams": [{"codec_type": "audio"}]})
    monkeypatch.setattr(v, "read_mono", lambda p, a, d: rng.normal(0, 0.1 if p == "render" else 1e-4, int(d * sr)))
    rec = {"id": "r1", "kind": "multicam", "frames": 9000, "files": [{"path": "L", "role": "L", "offsetFrames": 0}]}
    segs = [{"id": f"s{k}", "kind": "source", "recording": "r1", "cam": "L", "in": k * 600, "out": k * 600 + 600} for k in range(3)]
    layout = {"segments": [{"id": s["id"], "rec_in": s["in"], "rec_out": s["out"]} for s in segs]}
    failures, notes = v.rule_av_sync("render", {"fps": "60000/1001", "recordings": [rec], "segments": segs}, layout)
    assert not failures and notes
