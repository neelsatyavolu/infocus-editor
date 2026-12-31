"""Camera class of a frame every couple of seconds, using the skill's own classifier
(analyze.py, imported unchanged). Runs in a subprocess so the worker itself
doesn't need OpenCV:

    uv run --with numpy --with opencv-python --with pillow --with soundfile \
      python editor/frame_profile.py <skill scripts dir> <package dir> <video> [every_s]

Only keyframes are decoded (a camera file has one about every 4 s), which takes under a second instead of a full
decode; a file with too few of them is decoded in full. Prints one JSON object:
    {"classes": [M, L, R, FS, BLACK or OTHER, ...], "every_s": seconds between them, "green": share on a green screen}
"""
from __future__ import annotations

import json
import subprocess
import sys

SPARSE_S = 6.0  # keyframes further apart than this on average say too little


def frames(video: str, every: float, w: int, h: int, keyframes: bool):
    only = ["-skip_frame", "nokey"] if keyframes else ["-hwaccel", "auto"]
    pick = f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{every - 0.01})'"
    proc = subprocess.Popen(["ffmpeg", "-v", "error", *only, "-i", video, "-vf", f"{pick},scale={w}:{h}:flags=area",
                             "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            stdout=subprocess.PIPE)
    out, _ = proc.communicate()
    if proc.returncode:
        raise RuntimeError(f"ffmpeg couldn't read {video}")
    size = w * h * 3
    return [out[i:i + size] for i in range(0, len(out) - size + 1, size)]


def seconds(video: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                         capture_output=True, text=True, check=True).stdout
    return float(out)


def main(argv: list[str]) -> int:
    scripts, package, video = argv[0], argv[1], argv[2]
    every = float(argv[3]) if len(argv) > 3 else 2.0
    sys.path.insert(0, scripts)
    import analyze  # noqa: PLC0415 - the skill's module, from its own folder
    import numpy as np  # noqa: PLC0415
    from green_screen import is_green  # noqa: PLC0415

    mid = analyze.middle_set(package)
    w, h = analyze.SW, analyze.SH
    length = seconds(video)
    raw = frames(video, every, w, h, keyframes=True)
    if len(raw) * SPARSE_S < length:
        raw = frames(video, every, w, h, keyframes=False)
    pictures = [np.frombuffer(b, np.uint8).reshape(h, w, 3) for b in raw]
    classes = [analyze.classify(p, mid, green_as_camera=True) for p in pictures]
    green = sum(bool(is_green(p)) for p in pictures) / max(1, len(pictures))
    print(json.dumps({"classes": classes, "every_s": length / max(1, len(classes)), "green": green}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
