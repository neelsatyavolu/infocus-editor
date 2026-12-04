"""Masters the program audio so the whole show sits at one level: peaks at -6 dBFS, same loudness everywhere.

build_ffmpeg.py puts these finished WAVs on the program audio, cut to picture. Per program segment, written to <show_dir>/Audio/<id>.wav:
  - anchor segments (source): declipping when the recording has flat tops (a mic too hot at the board), then
    room-noise reduction (rumble, hiss, and the pauses pulled down), then dynamic normalization (evens out quiet vs loud mics, even within a two-shot, without pumping room noise), a gentle 3:1 voice compressor (mics differ in crest factor: one anchor's peaks
    sat 8 dB over her average, the other's 14 dB, so a -6 dBFS peak alone left them 5 dB apart), a trim so every
    segment has the same integrated loudness, then a limiter at the peak ceiling so plosives/laughs never pass it
  - packages (file segments with "audio": "match"): matched to the anchors' loudness, then the same limiter
  - intro / outro music (other file segments): one static gain
Then every segment, whatever its kind, gets one last static gain so its true peak (4x oversampled) sits exactly at
the ceiling. A throw or package whose loudest moment is under the ceiling is raised (at most +6 dB); one that
can't get there within +6 dB (near silence) is reported in the output and levels.json ("reached": false), never forced.
Digital near-silence (under -60 LUFS) isn't loudness-trimmed at all.
Each file is exactly as long as the segment's picture on the timeline.

    uv run --with numpy python master_audio.py <show_dir>
edl.json "audio": {"peak_dbfs": -6, "dialogue_lufs": -16, "channels": [0, 1]}  (these are the defaults; -16 LUFS puts
compressed dialogue's peaks right at the ceiling, so the final peak gain is ~0 and segments stay within ~1.5 dB)
Anchor audio comes from each take's recording: its M camera file if it has one, else its program file, at that
file's offset (edl "recordings").
"""
import json
import os
import re
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import expand, fps_value, load_edl, probe, segment_audio  # noqa: E402

SR = 48000
# The compressor only takes the peaks: dynaudnorm leaves speech about -17 dBFS RMS, so a -14 dB threshold at 2:1 with
# a 20 ms attack evens out the mics' crest factors and lets words keep their rise and fall. (12-04-2026: 3:1 at
# -24 dB with a 5 ms attack squeezed every word to one level, 9 dB of range down to 3, and the show sounded unnatural.)
LEVEL = ("dynaudnorm=f=200:g=11:p=0.5:m=10:s=0,"           # ~2 s smoothing: follows speakers, not syllables
         "acompressor=threshold=-14dB:ratio=2:attack=20:release=250:knee=6")


def limiter(peak_dbfs):
    """Brick-wall limit at the ceiling, run 4x oversampled so inter-sample (true) peaks stay under it too;
    dense music otherwise overshoots by 1-2 dB once it's encoded to AAC."""
    return (f"aresample={SR * 4},alimiter=limit={10 ** (peak_dbfs / 20):.4f}:attack=3:release=60:level=false:latency=true,"
            f"aresample={SR}")


def pcm(src, start, dur, af):
    out = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{start:.6f}", "-t", f"{dur:.6f}", "-i", src, "-af", af,
                          "-ar", str(SR), "-ac", "2", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(out, np.float32).reshape(-1, 2)


def filt(x, af):
    """Run an ffmpeg filter chain on in-memory stereo float samples."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af", af,
                          "-ar", str(SR), "-ac", "2", "-f", "f32le", "-"],
                         input=np.ascontiguousarray(x).tobytes(), capture_output=True, check=True).stdout
    return np.frombuffer(out, np.float32).reshape(-1, 2)


# A mic run too hot at the board records flat tops (11-18-2026: 5-20% of samples at 0 dBFS). adeclip rebuilds them;
# at its default threshold it skips clipping that dense, t=1 catches it. Two passes with its default 55 ms window
# rebuild clean speech clipped to 18% flat at 14.5 dB SNR, against 10.5 dB for one 20 ms pass (6% flat: 22.3 vs 17.5).
DECLIP_PASS = "adeclip=w=55:o=75:a=8:t=1"
DECLIP = f"{DECLIP_PASS},{DECLIP_PASS}"
DECLIP_MIN_PCT = 0.05      # under this, a few flat samples are chance; leave the audio alone
HOT_MIC_PCT = 1.0          # over this, warn that the mic gain was too hot


# Room noise (12-02-2026: HVAC rumble under 200 Hz plus hiss, about -53 dB under speech at -17 dB) that LEVEL then
# lifts in every pause. A high-pass takes the rumble, afftdn the steady hiss (its noise floor set from the segment's
# own), and a soft expander pulls the pauses down (1.5:1, at most 9 dB) from GATE_OVER_FLOOR above that floor, so a
# quiet mic is never gated. Kept light on purpose (12-04-2026): 20 dB of afftdn with noise tracking warbled and dulled
# the consonants, and pauses pulled down 20 dB sounded like the mic cutting out.
HIGHPASS = "highpass=f=80:p=2"
NOISE_REDUCTION_DB = 12
GATE_OVER_FLOOR = 12       # dB over the noise floor where the expander lets go
GATE_RANGE = 0.35          # the expander pulls pauses down at most this far (about -9 dB)
# afftdn's output trails its input by 25 ms at 48 kHz (its FFT window). Uncorrected, every anchor segment's sound came
# out late (12-04-2026, caught by the render check). Pad the end by that much and drop it from the start.
AFFTDN_DELAY = 1200        # samples
PAUSE_GAP = 25             # dB the quietest windows must sit under the loud ones to be pauses, not quiet speech
NOISE_WINDOW = SR // 10    # 100 ms windows; the quietest 10% of them are the noise floor


def levels_db(x):
    """(noise floor, speech level) in dBFS: the 10th and 90th percentiles of the 100 ms RMS levels."""
    n = len(x) // NOISE_WINDOW
    if not n:
        return -120.0, -120.0
    rms = np.sqrt((x[:n * NOISE_WINDOW].reshape(n, NOISE_WINDOW, -1) ** 2).mean((1, 2)))
    lo, hi = np.percentile(rms, [10, 90])
    return float(20 * np.log10(lo + 1e-9)), float(20 * np.log10(hi + 1e-9))


def noise_floor_db(x):
    """The segment's noise floor: the 10th percentile of its 100 ms RMS levels, in dBFS."""
    return levels_db(x)[0]


def denoise(x):
    """High-pass, then, when the segment has real pauses, afftdn and an expander set from its noise floor. A take
    with none (talk throughout) puts its 10th percentile on quiet speech, which both would turn down: high-pass only.
    Comes out exactly as long as `x` and in sync with it."""
    floor, speech = levels_db(x)
    if speech - floor < PAUSE_GAP:          # no pauses: the floor is quiet speech, and talk hides the hiss anyway
        return fit(filt(x, HIGHPASS), len(x))
    nf = float(np.clip(floor, -80, -20))
    threshold = min(1.0, 10 ** ((floor + GATE_OVER_FLOOR) / 20))
    chain = (f"{HIGHPASS},apad=pad_len={AFFTDN_DELAY},afftdn=nr={NOISE_REDUCTION_DB}:nf={nf:.1f},"
             f"atrim=start_sample={AFFTDN_DELAY},asetpts=PTS-STARTPTS,"
             f"agate=threshold={threshold:.6f}:ratio=1.5:range={GATE_RANGE}:attack=10:release=300")
    return fit(filt(x, chain), len(x))


def clipped_pct(x):
    """Percent of samples sitting flat at the channel's peak (two or more in a row): what clipping leaves behind."""
    pct = []
    for ch in x.T:
        top = np.abs(ch) >= 0.999 * (np.abs(ch).max() + 1e-12)
        flat = top & (np.r_[top[1:], False] | np.r_[False, top[:-1]])
        pct.append(flat.mean() * 100 if len(ch) else 0.0)
    return float(max(pct))


def loudness(x):
    r = subprocess.run(["ffmpeg", "-nostats", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-af", "ebur128",
                        "-f", "null", "-"], input=np.ascontiguousarray(x).tobytes(), capture_output=True).stderr.decode()
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", r)[-1])


MAX_LIFT_DB = 6.0
SILENT_LUFS = -60.0


def true_peak_db(x):
    """Peak of the 4x-oversampled signal, so inter-sample peaks count (what an AAC encode will show)."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-",
                          "-af", f"aresample={SR * 4}", "-f", "f32le", "-"],
                         input=np.ascontiguousarray(x).tobytes(), capture_output=True, check=True).stdout
    return float(20 * np.log10(np.abs(np.frombuffer(out, np.float32)).max() + 1e-9))


def to_peak(x, peak_dbfs):
    """One static gain so the true peak sits at peak_dbfs. Cuts are unlimited; boosts stop at MAX_LIFT_DB.
    Returns (signal, gain in dB, whether the ceiling was reached)."""
    gain = peak_dbfs - true_peak_db(x)
    reached = gain <= MAX_LIFT_DB
    gain = min(gain, MAX_LIFT_DB)
    return x * np.float32(10 ** (gain / 20)), gain, reached


def fit(x, n):
    """Exactly n samples: pad with silence or trim, so audio and picture line up to the sample."""
    return x[:n] if len(x) >= n else np.vstack([x, np.zeros((n - len(x), 2), np.float32)])


def write(x, path):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-",
                    "-c:a", "pcm_s24le", path], input=np.ascontiguousarray(x).tobytes(), check=True)


def main():
    show_dir = sys.argv[1]
    edl = load_edl(show_dir)
    fps = fps_value(edl["fps"])
    cfg = {"peak_dbfs": -6.0, "dialogue_lufs": -16.0, "channels": [0, 1], **edl.get("audio", {})}

    def pan_for(path):
        have = next(st["channels"] for st in probe(path)["streams"] if st["codec_type"] == "audio")
        ch = [min(c, have - 1) for c in cfg["channels"]]
        return f"pan=stereo|c0=c{ch[0]}|c1=c{ch[-1]}"
    out_dir = os.path.join(show_dir, "Audio")
    os.makedirs(out_dir, exist_ok=True)
    report = []
    for seg in edl["segments"]:
        if seg["kind"] == "placeholder":
            continue
        out = os.path.join(out_dir, f"{seg['id']}.wav")
        if seg["kind"] == "source":
            frames = seg["out"] - seg["in"]
            audio, offset = segment_audio(edl, seg)     # the recording's M file, else its program file
            pan = pan_for(audio)
            start, dur = (seg["in"] + offset) / fps, frames / fps
            raw = pcm(audio, start, dur, pan)
            clipped = clipped_pct(raw)
            declipped = clipped >= DECLIP_MIN_PCT
            if declipped:
                raw = filt(raw, DECLIP)
            raw = denoise(raw)
            measured = loudness(filt(raw, f"{LEVEL},{limiter(cfg['peak_dbfs'])}"))
            trim = cfg["dialogue_lufs"] - measured if measured > SILENT_LUFS else 0.0
            x = filt(raw, f"{LEVEL},volume={trim:.2f}dB,{limiter(cfg['peak_dbfs'])}")
        else:
            clipped, declipped = 0.0, False
            path = expand(seg["path"], edl)
            frames = round(float(probe(path)["format"]["duration"]) * fps)   # what the timeline will show
            dur = frames / fps
            raw = pcm(path, 0, dur, "anull")
            if seg.get("audio") == "match":       # packages: already mixed, so match the anchors' loudness + limit
                measured = loudness(raw)
                trim = cfg["dialogue_lufs"] - measured if measured > SILENT_LUFS else 0.0
                x = pcm(path, 0, dur, f"volume={trim:.2f}dB,{limiter(cfg['peak_dbfs'])}")
            else:                                 # intro / outro music: the peak gain below does it all
                trim, x = 0.0, raw
        x = fit(x, int(np.ceil(frames / fps * SR)) + int(SR / fps))   # one spare frame: the builder trims to the exact frame
        x, lift, reached = to_peak(x, cfg["peak_dbfs"])
        write(x, out)
        peak = true_peak_db(x)
        report.append({"id": seg["id"], "file": out, "trim_db": round(float(trim), 2), "lift_db": round(float(lift), 2),
                       "lufs": round(loudness(x), 1), "peak_dbfs": round(peak, 1), "reached": bool(reached),
                       "seconds": round(len(x) / SR, 3), "clipped_pct": round(clipped, 2), "declipped": declipped})
        note = "" if reached else f"   ⚠️ can't reach {cfg['peak_dbfs']} dBFS within +{MAX_LIFT_DB:.0f} dB (near silence?)"
        if clipped >= HOT_MIC_PCT:
            note += f"   ⚠️ {clipped:.1f}% clipped in the recording (declipped): mic gain too hot at the board"
        print(f"{seg['id']:22} trim {trim:+6.2f} dB  lift {lift:+5.2f} dB   {report[-1]['lufs']:6.1f} LUFS   "
              f"true peak {peak:5.1f} dBFS{note}", flush=True)
    with open(os.path.join(out_dir, "levels.json"), "w") as f:
        json.dump({"settings": cfg, "segments": report}, f, indent=1)


if __name__ == "__main__":
    main()
