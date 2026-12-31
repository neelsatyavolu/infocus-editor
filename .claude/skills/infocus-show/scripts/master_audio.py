"""Masters the program audio so the whole show sits at one level: peaks at -6 dBFS, same loudness everywhere.

build_ffmpeg.py puts these finished WAVs on the program audio, cut to picture. Per program segment, written to <show_dir>/Audio/<id>.wav:
  - anchor segments (source): declipping when the recording has flat tops (a mic too hot at the board), then
    room-noise reduction (a high-pass and RNNoise), then dynamic normalization (evens out quiet vs loud mics, even within a two-shot, without pumping room noise), a gentle 3:1 voice compressor (mics differ in crest factor: one anchor's peaks
    sat 8 dB over her average, the other's 14 dB, so a -6 dBFS peak alone left them 5 dB apart), a trim so every
    segment has the same integrated loudness, then a limiter at the peak ceiling so plosives/laughs never pass it
    Before that voice_polish.py repairs a dead or backwards channel, and after the levelling it brings an off-tone
    mic into the range of natural speech and holds down harsh "s" sounds and thumps; a good mic is left alone.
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
from concurrent.futures import ThreadPoolExecutor

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import voice_polish  # noqa: E402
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
# Windows that overlap by half do better than by 75% (0.3-3 dB on three shows' speech, at 6% and 20%) in half the time.
DECLIP_PASS = "adeclip=w=55:o=50:a=8:t=1"
DECLIP = f"{DECLIP_PASS},{DECLIP_PASS}"
DECLIP_HOP = 1320          # samples between adeclip's windows (55 ms, half overlapping, at 48 kHz)
DECLIP_PIECE, DECLIP_MARGIN = 72 * DECLIP_HOP, 8 * DECLIP_HOP       # about 2 s, with 0.2 s either side
DECLIP_WORKERS = 8         # more don't help: the slower cores add nothing
DECLIP_MIN_PCT = 0.05      # under this, a few flat samples are chance; leave the audio alone
HOT_MIC_PCT = 1.0          # over this, warn that the mic gain was too hot


# Room noise (12-02-2026: HVAC rumble under 200 Hz plus hiss, about -53 dB under speech at -17 dB) that LEVEL then
# lifts in every pause. A high-pass takes the rumble under the voice, then RNNoise (ffmpeg arnndn), a small neural
# denoiser trained to keep voice and drop recording noise, takes the rest without touching the voice's tone.
# 12-11-2026: the afftdn + expander chain that came before it left the pauses as noisy as the raw mic (23 dB under
# speech) and still dulled the voice; producers called it muffled. On that show this chain pulls the pauses 25 dB
# under speech with the speech spectrum unchanged to 0.5 dB, matching Resolve's Voice Isolation.
HIGHPASS = "highpass=f=80:p=2"
RNNOISE_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models", "rnnoise-voice-recording.rnnn")
# arnndn's output trails its input by 480 samples at 48 kHz (one 10 ms frame); afftdn's did by 25 ms and every anchor
# segment came out late (12-04-2026). Pad the end by that much and drop it from the start.
RNNOISE_DELAY = 480        # samples
RNNOISE_FRAME = 480        # it works in whole frames, and leaves the rest of a part-filled last one as random memory


def filter_path(path):
    """A file path as an ffmpeg filter option value inside a filtergraph: escaped once for the option (':' '\\' and
    quotes) and again for the filtergraph (those plus ',' ';' '[' ']'), so any checkout folder works."""
    value = re.sub(r"([\\:'])", r"\\\1", path)
    return re.sub(r"([\\'\[\],;])", r"\\\1", value)


def denoise(x):
    """High-pass, then RNNoise. Comes out exactly as long as `x` and in sync with it."""
    chain = (f"{HIGHPASS},apad=pad_len={RNNOISE_DELAY},arnndn=m={filter_path(RNNOISE_MODEL)},"
             f"atrim=start_sample={RNNOISE_DELAY},asetpts=PTS-STARTPTS")
    whole = np.pad(x, ((0, -len(x) % RNNOISE_FRAME), (0, 0)))
    return fit(filt(whole, chain), len(x))


def declip(x):
    """DECLIP over x, in pieces side by side: adeclip uses one core and is slow on dense clipping (several seconds
    per second of sound). Pieces start on its window grid with a margin that is thrown away, so the result is the same to the sample."""
    def piece(a):
        start = max(0, a - DECLIP_MARGIN)
        return filt(x[start:a + DECLIP_PIECE + DECLIP_MARGIN], DECLIP)[a - start:a - start + DECLIP_PIECE]
    with ThreadPoolExecutor(min(DECLIP_WORKERS, os.cpu_count() or 1)) as pool:
        return np.concatenate(list(pool.map(piece, range(0, len(x), DECLIP_PIECE))))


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


EDGE_S = 0.1                   # a segment's first and last moments, where the cut can click
MAX_LIFT_DB = 6.0
QUIET_LU = 1.5                 # how far under the loudness target a peaky take may stay (the check allows 2)
MAX_PUSH_DB, PUSHES = 5.0, 4
SILENT_LUFS = -60.0


def true_peak_db(x):
    """Peak of the 4x-oversampled signal, so inter-sample peaks count (what an AAC encode will show)."""
    out = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-",
                          "-af", f"aresample={SR * 4}", "-f", "f32le", "-"],
                         input=np.ascontiguousarray(x).tobytes(), capture_output=True, check=True).stdout
    return float(20 * np.log10(np.abs(np.frombuffer(out, np.float32)).max() + 1e-9))


def to_peak(x, peak_dbfs):
    """One static gain so the true peak sits at peak_dbfs. Cuts are unlimited; boosts stop at MAX_LIFT_DB.
    The peak is read without the first and last EDGE_S (as verify_render.py reads it): a click where the take is cut
    is held at the ceiling there instead of turning the whole take down.
    Returns (signal, gain in dB, whether the ceiling was reached)."""
    edge = int(EDGE_S * SR)
    inside = x[edge:-edge] if len(x) > 4 * edge else x
    gain = peak_dbfs - true_peak_db(inside)
    reached = gain <= MAX_LIFT_DB
    gain = min(gain, MAX_LIFT_DB)
    out = x * np.float32(10 ** (gain / 20))
    if inside is not x:
        ceiling = np.float32(10 ** (peak_dbfs / 20))
        out = np.concatenate([np.clip(out[:edge], -ceiling, ceiling), out[edge:-edge], np.clip(out[-edge:], -ceiling, ceiling)])
    return out, gain, reached


def level_speech(even, target, peak_dbfs):
    """Speech, already evened out by LEVEL, brought to `target` LUFS under the ceiling. Returns (signal, trim in dB).
    A take with sharp peaks loses part of its trim to the limiter and lands quiet (10-23-2026: -18.3 for -16, under
    verify_render.py's floor), so it is pushed again, only until it's within QUIET_LU: more would squash the words."""
    def at(trim):
        return filt(even, f"volume={trim:.2f}dB,{limiter(peak_dbfs)}")
    measured = loudness(at(0.0))
    if measured <= SILENT_LUFS:
        return at(0.0), 0.0
    trim = target - measured
    x, limit = at(trim), trim + MAX_PUSH_DB
    for _ in range(PUSHES):
        short = target - QUIET_LU - loudness(x)
        if short <= 0 or trim >= limit:
            break
        trim = min(limit, trim + 1.5 * short + 0.2)            # the limiter takes about a third of it back
        x = at(trim)
    return x, trim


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
            raw, wiring = voice_polish.live(pcm(audio, start, dur, pan))
            clipped = clipped_pct(raw)
            declipped = clipped >= DECLIP_MIN_PCT
            if declipped:
                raw = declip(raw)
            raw = denoise(raw)
            even, notes = voice_polish.polish(filt(raw, LEVEL))
            x, trim = level_speech(even, cfg["dialogue_lufs"], cfg["peak_dbfs"])
        else:
            clipped, declipped, wiring, notes = 0.0, False, "", {}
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
                       "seconds": round(len(x) / SR, 3), "clipped_pct": round(clipped, 2), "declipped": declipped, **({"wiring": wiring} if wiring else {}), **notes})
        note = "" if reached else f"   ⚠️ can't reach {cfg['peak_dbfs']} dBFS within +{MAX_LIFT_DB:.0f} dB (near silence?)"
        if clipped >= HOT_MIC_PCT:
            note += f"   ⚠️ {clipped:.1f}% clipped in the recording (declipped): mic gain too hot at the board"
        if wiring:
            note += f"   ⚠️ {wiring} in the recording (repaired)"
        print(f"{seg['id']:22} trim {trim:+6.2f} dB  lift {lift:+5.2f} dB   {report[-1]['lufs']:6.1f} LUFS   "
              f"true peak {peak:5.1f} dBFS{note}", flush=True)
    with open(os.path.join(out_dir, "levels.json"), "w") as f:
        json.dump({"settings": cfg, "segments": report}, f, indent=1)


if __name__ == "__main__":
    main()
