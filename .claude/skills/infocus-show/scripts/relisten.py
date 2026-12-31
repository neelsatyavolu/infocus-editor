"""Hears each chosen take again on its own before anything renders. Whisper tidies a stumble away when it reads a whole
recording ("That does it, oh, sorry. That does it for today" becomes one clean line), so a flub could be cut into the
show unseen. A take at a time, with a prompt that itself stumbles, it writes them down. (Over a whole recording the
same prompt loses real words, so the main transcript goes without it.)
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from analyze import srt_lines, timed_words  # noqa: E402
from common import WHISPER_MODEL, fps_value, recording_of  # noqa: E402

PROMPT = "Um, so, uh, I was, I was going to, hmm. Okay, let me, let me start over."
CREW = re.compile(r"\b(teleprompter|scroll (?:down|up)|from the top|run it back|start over|oh,? sorry|my bad|"
                  r"(?:do|say) (?:it|that) again)\b", re.I)
SAME_WORDS, WITHIN_S = 3, 15
WORKERS = 3


def listen(wav, start, end):
    """[(start, end, text)] of one take, in seconds from its start; None when whisper failed."""
    with tempfile.TemporaryDirectory() as tmp:
        part, stem = os.path.join(tmp, "take.wav"), os.path.join(tmp, "take")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", wav, part],
                       check=True)
        done = subprocess.run(["whisper-cli", "-m", WHISPER_MODEL, "-f", part, "-l", "en", "-ml", "60", "-sow", "-osrt",
                               "-of", stem, "-np", "--prompt", PROMPT], capture_output=True)
        return None if done.returncode or not os.path.exists(stem + ".srt") else srt_lines(stem + ".srt")


def flub(lines):
    """Why these lines sound like a mistake was left in (crew talk, or a sentence started twice), or None."""
    crew = CREW.search(" ".join(text for _, _, text in lines))
    if crew:
        return f'"{crew.group(0)}"'
    raw = [w for _, _, text in lines for w in text.split()]
    words = [(plain, at, i == 0 or raw[i - 1][-1] in ".?!") for i, (_, _, plain, at) in enumerate(timed_words(lines))]
    words = [w for w in words if w[0]]
    for i, (_, at, starts) in enumerate(words):
        for j in range(i + SAME_WORDS, len(words)):
            if words[j][1] - at > WITHIN_S:
                break
            n = 0
            while j + n < len(words) and i + n < j and words[i + n][0] == words[j + n][0]:
                n += 1
            if n >= SAME_WORDS and (i + n == j or (starts and words[j][2])):
                return f'"{" ".join(w[0] for w in words[i:i + n])}" said twice'
    return None


def chosen(edl, show_dir):
    """{take id: (segment, its key in heard.json, the recording's sound)}, without the ones confirmed with `heard_ok`."""
    takes = {}
    for seg in edl["segments"]:
        if seg["kind"] != "source" or seg.get("heard_ok") == [seg["in"], seg["out"]]:
            continue
        rid = recording_of(edl, seg)["id"]
        wav = next((p for p in (os.path.join(show_dir, "analysis", rid, "audio16k.wav"),
                                os.path.join(show_dir, "analysis", "audio16k.wav")) if os.path.exists(p)), None)
        if wav:
            takes[seg["id"]] = (seg, f"{rid}:{seg['in']}-{seg['out']}", wav)
    return takes


def remembered(show_dir):
    try:
        with open(os.path.join(show_dir, "check", "heard.json")) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):                # (a run stopped while writing it)
        return {}


def unheard(edl, show_dir):
    """The takes whisper failed on, after check()."""
    heard = remembered(show_dir)
    return [i for i, (_, key, _) in chosen(edl, show_dir).items() if key not in heard]


def check(edl, show_dir):
    """One sentence per take that seems to have a flub in it. `heard_ok` on a take, with its in and out, says it's fine."""
    fps = fps_value(edl["fps"])
    memo = os.path.join(show_dir, "check", "heard.json")
    heard, takes = remembered(show_dir), chosen(edl, show_dir)
    new = {key: (wav, seg["in"] / fps, seg["out"] / fps) for seg, key, wav in takes.values() if key not in heard}
    with ThreadPoolExecutor(WORKERS) as pool:
        found = dict(zip(new, pool.map(lambda take: listen(*take), new.values())))
    heard = {**heard, **{key: lines for key, lines in found.items() if lines is not None}}
    if new:
        os.makedirs(os.path.dirname(memo), exist_ok=True)
        with open(memo + ".tmp", "w") as f:
            json.dump(heard, f)
        os.replace(memo + ".tmp", memo)
    out = []
    for seg, key, _ in takes.values():
        if key not in heard:
            print(f"couldn't listen to take '{seg['id']}' again (whisper failed); it goes to review", flush=True)
            continue
        why = flub(heard[key])
        if why:
            text = " ".join(line[2] for line in heard[key])
            out.append(f"take '{seg['id']}' may have a mistake left in it: {why}. Heard on its own it says: {text} "
                       f"Move its in or out past the mistake (or split the take around it); if it's meant to be said like "
                       f"that, add \"heard_ok\": [{seg['in']}, {seg['out']}] to the segment")
    return out
