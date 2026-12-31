"""build_ffmpeg.encode: a hardware encode that came out short is tried again before the slow software encoder."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import build_ffmpeg  # noqa: E402


@pytest.fixture
def run_encode(monkeypatch, tmp_path):
    def go(frame_counts, hardware=True):
        counts, used = iter(frame_counts), []

        def fake(cmd, **_):
            used.append(next(c for c in cmd if c in ("h264_videotoolbox", "libx264")))
            Path(cmd[-1]).touch()
            return subprocess.CompletedProcess(cmd, 0, "", "")
        monkeypatch.setattr(build_ffmpeg.subprocess, "run", fake)
        monkeypatch.setattr(build_ffmpeg, "encoders", lambda: hardware)
        monkeypatch.setattr(build_ffmpeg, "video_frames", lambda path: next(counts))
        return build_ffmpeg.encode([], "", "a.wav", str(tmp_path / "o.mp4"), "60000/1001", 100), used
    return go


def test_a_short_hardware_encode_is_tried_again(run_encode):
    assert run_encode([91, 100]) == ("h264_videotoolbox", ["h264_videotoolbox"] * 2)


def test_two_short_hardware_encodes_fall_back_to_software(run_encode):
    assert run_encode([91, 95, 100]) == ("libx264", ["h264_videotoolbox"] * 2 + ["libx264"])


def test_a_mac_without_the_hardware_encoder_goes_straight_to_software(run_encode):
    assert run_encode([100], hardware=False) == ("libx264", ["libx264"])
