"""Placing each cut to the frame with video, inside the window the audio alignment found.

Audio can't tell where a cut falls inside a pause, and cuts usually fall in pauses. Video can: around each
audio cut (±1.5 s) the aired frames are compared with the frames each side's source would show at its offset
(small grayscale frames, each standardised, so grading and level changes don't matter). The cut is the frame
that best splits "looks like the left source" from "looks like the right source"; an unknown side counts as a
flat error of 0.6 (matching frames score about 0.1, unrelated ones about 1.1).
"""
from __future__ import annotations

import subprocess
from fractions import Fraction
from math import floor
from pathlib import Path

import numpy as np

from bench.align import Span

WIDTH, HEIGHT = 64, 36
REFINE_S = 1.5
UNKNOWN_ERR = 0.6


def best_split(gain: np.ndarray) -> int:
    """The k that maximises gain[:k].sum(): frames before k favour the left side."""
    return int(np.argmax(np.concatenate([[0.0], np.cumsum(gain)])))


def _standardise(frames: np.ndarray) -> np.ndarray:
    flat = frames.reshape(len(frames), -1).astype(np.float64)
    flat = flat - flat.mean(axis=1, keepdims=True)
    return flat / np.maximum(flat.std(axis=1, keepdims=True), 1e-6)


def _errors(aired: np.ndarray, ref: np.ndarray | None) -> np.ndarray:
    if ref is None:
        return np.full(len(aired), UNKNOWN_ERR)
    n = min(len(aired), len(ref))
    err = np.full(len(aired), 10.0)  # before the start or past the end of a source: certainly not that source
    have = ~np.isnan(ref[:n]).any(axis=(1, 2)) if n else np.zeros(0, bool)
    if have.any():
        idx = np.flatnonzero(have)
        err[idx] = np.abs(_standardise(aired[idx]) - _standardise(ref[idx])).mean(axis=1)
    return err


def split_frames(aired: np.ndarray, left: np.ndarray | None, right: np.ndarray | None) -> int:
    return best_split(_errors(aired, right) - _errors(aired, left))


def probe_fps(path: Path) -> Fraction:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=r_frame_rate", "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                         check=True).stdout.strip()
    return Fraction(out or "60000/1001")


def read_frames(path: Path, start_s: float, count: int, fps: Fraction) -> np.ndarray:
    """`count` small grayscale frames from start_s on, resampled to fps (fewer if the file ends)."""
    if start_s < 0 or count <= 0:
        return np.zeros((0, HEIGHT, WIDTH))
    proc = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start_s:.4f}", "-i", str(path), "-an",
                           "-vf", f"fps={fps},scale={WIDTH}:{HEIGHT},format=gray", "-frames:v", str(count),
                           "-f", "rawvideo", "-"], capture_output=True, check=False)
    data = np.frombuffer(proc.stdout, dtype=np.uint8)
    return data[:len(data) // (WIDTH * HEIGHT) * WIDTH * HEIGHT].reshape(-1, HEIGHT, WIDTH)


def _side(span: Span, files: dict[str, Path], lo: float, n: int, fps: Fraction) -> np.ndarray | None:
    """The frames this side's source would show over the window; NaN frames where it has none (t < 0)."""
    if span.source not in files:
        return None
    start = lo + span.source_start_s - span.aired_start_s
    pad = min(n, max(0, int(np.ceil(-start * fps)))) if start < 0 else 0
    got = read_frames(files[span.source], start + pad / float(fps), n - pad, fps).astype(np.float64)
    return np.concatenate([np.full((pad, HEIGHT, WIDTH), np.nan), got]) if pad else got


def refine(aired: Path, spans: list[Span], files: dict[str, Path]) -> list[Span]:
    """The spans with every boundary moved to the frame the video says it is."""
    fps = probe_fps(aired)
    out = list(spans)
    for i in range(len(out) - 1):
        left, right = out[i], out[i + 1]
        if left.source not in files and right.source not in files:
            continue
        cut = left.aired_end_s
        lo = max(cut - REFINE_S, left.aired_start_s)
        lo = floor(lo * fps) / fps
        hi = min(cut + REFINE_S, right.aired_end_s)
        n = int((hi - lo) * fps)
        frames = read_frames(aired, float(lo), n, fps)
        if not len(frames):
            continue
        k = split_frames(frames, _side(left, files, float(lo), n, fps), _side(right, files, float(lo), n, fps))
        new = float(lo + Fraction(k) / fps)
        shift = new - right.aired_start_s
        out[i] = Span(left.aired_start_s, new, left.source, left.source_start_s, left.confidence)
        out[i + 1] = Span(new, right.aired_end_s, right.source, right.source_start_s + shift, right.confidence)
    return out
