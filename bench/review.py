"""By-eye check of a hand key: per take, the aired frame just inside each cut beside the recording's frame there."""
from __future__ import annotations

import io
import json
import subprocess
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw

WIDTH = 320
INSIDE_S = 0.25


def _frame(path: Path, t: float) -> Image.Image:
    proc = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(path), "-frames:v", "1",
                           "-vf", f"scale={WIDTH}:-2", "-f", "image2pipe", "-vcodec", "png", "-"],
                          capture_output=True, check=False)
    if not proc.stdout:
        return Image.new("RGB", (WIDTH, WIDTH * 9 // 16), "gray")
    return Image.open(io.BytesIO(proc.stdout)).convert("RGB")


def sheet(show: Path, out: Path) -> Path:
    key = json.loads((show / "golden" / "expected.json").read_text())
    fps = Fraction(key["fps"])
    from bench.keys import aired_file
    aired = aired_file(show)
    if aired is None:
        raise FileNotFoundError(f"{show}: no single finished aired file")
    recording = next((show / "recordings").glob("*.mov"))
    pairs = []
    for take in (s for s in key["segments"] if s["kind"] == "source"):
        length = float((take["out"] - take["in"]) / fps)
        start = float(take["in"] / fps)
        pairs.append((f"{take['id']} in f{take['in']}", take["aired_s"] + INSIDE_S, start + INSIDE_S))
        pairs.append((f"{take['id']} out f{take['out']}", take["aired_s"] + length - INSIDE_S,
                      start + length - INSIDE_S))
    h = WIDTH * 9 // 16
    img = Image.new("RGB", (WIDTH * 2 + 10, (h + 20) * len(pairs)), "white")
    draw = ImageDraw.Draw(img)
    for row, (label, t_aired, t_src) in enumerate(pairs):
        y = row * (h + 20)
        draw.text((4, y + 2), f"{label}   aired {t_aired:.2f}s | recording {t_src:.2f}s", fill="black")
        img.paste(_frame(aired, t_aired).resize((WIDTH, h)), (0, y + 18))
        img.paste(_frame(recording, t_src).resize((WIDTH, h)), (WIDTH + 10, y + 18))
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, quality=85)
    return out
