"""What every edit needs before the first decision: each recording analyzed, submitted media fetched, and the parts of
edl.json that aren't judgment. The worker runs it before the agent starts.

    uv run --with numpy --with opencv-python --with pillow --with soundfile python prep.py <job_dir>
Writes show/analysis/ (see analyze.py and analyze_cameras.py), show/edl-start.json (the head of the cut list: show, fps,
package, theme, recordings, intro, packages, outro) and show/analysis/prep.md (what was found, and what to look at).
A step that fails is named in prep.md with its command. A recording that is already analyzed is left alone.
Exit 0 = everything worked, 1 = something in prep.md needs doing by hand.
"""
import json
import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import SCRIPTS, THEMES, picked_intro, probe, season_theme  # noqa: E402
from progress import write_status  # noqa: E402

GREEN_SAMPLES = 6
LOG_TAIL = 800
REPORTS = {"program": ("analyze.py", "analysis.json", "report.md"), "multicam": ("analyze_cameras.py", "multicam.json", "multicam.md")}


def run_script(cmd, log):
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "w") as f:
        return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT).returncode


def is_green_show(recs):
    """Whether any camera file is a raw green screen (most of a few frames spread over it)."""
    import numpy as np
    from green_screen import is_green
    for rec in recs:
        for f in rec["files"]:
            seconds = float(probe(f["path"])["format"]["duration"])
            green = 0
            for k in range(GREEN_SAMPLES):
                raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{seconds * (k + 0.5) / GREEN_SAMPLES:.2f}", "-i", f["path"],
                                      "-frames:v", "1", "-vf", "scale=480:270:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24",
                                      "-"], capture_output=True).stdout
                if len(raw) == 480 * 270 * 3:
                    green += is_green(np.frombuffer(raw, np.uint8).reshape(270, 480, 3))
            if green > GREEN_SAMPLES / 2:
                return True
    return False


def analyze_command(brief, rec):
    name, _, _ = REPORTS[rec["kind"]]
    show = brief["showDir"]
    head = [sys.executable, os.path.join(SCRIPTS, name)]
    if rec["kind"] == "multicam":
        return [*head, show, brief["recordings"], rec["id"]]
    return [*head, rec["files"][0]["path"], show, "--out", os.path.join(show, "analysis", rec["id"])]


def by_hand(cmd):
    return "uv run --with numpy --with opencv-python --with pillow --with soundfile python " + shlex.join(cmd[1:])


def theme_for(brief):
    """(theme for edl.json, note): the date's look, or the regular one when its files aren't on this Mac."""
    theme = season_theme(brief["showDate"])
    if theme and not os.path.exists(os.path.join(brief["packageDir"], THEMES[theme]["intro"])):
        return "", (f"The date calls for the {theme} look, but its files aren't on this Mac, so this uses the regular look. "
                    f"Flag an `other` decision saying the {theme} graphics aren't on this editing Mac.")
    return theme, None


def starting_edl(brief, data, theme, recomposite):
    year, month, day = brief["showDate"].split("-")
    edl = {"show": f"InFocus Show {month}-{day}-{year}", "fps": data["fps"], "package": brief["packageDir"],
           "recordings": data["recordings"]}
    if theme or season_theme(brief["showDate"]):
        edl["theme"] = theme
    if brief.get("intros"):
        edl["intros"] = brief["intros"]
    if recomposite:
        edl["recomposite"] = True
    packages = [{"id": f"package_{i + 1}", "kind": "file", "path": p["localPath"], "audio": "match"}
                for i, p in enumerate(brief.get("packages") or [])]
    edl["segments"] = [{"id": "intro", "kind": "file", "path": "{PACKAGE}/" + picked_intro(edl, brief["packageDir"])},
                       *packages, {"id": "outro", "kind": "file", "path": "{PACKAGE}/" + THEMES[theme]["outro"]}]
    edl["overlays"] = []
    return edl


def report(brief, recs, theme, note, recomposite, green, failed, media):
    show = Path(brief["showDir"])
    lines = ["# Prepared for this edit", "",
             f"- Theme from the date: **{theme or 'regular look'}**. A note or house rule asking for another look wins.",
             f"- Re-composite: **{'on' if recomposite else 'off'}**" + (" (green-screen recording)" if green else
                                                                    " (the producer ticked it)" if recomposite else
                                                                    ". A note or house rule can turn it on.")]
    if note:
        lines.append(f"- {note}")
    lines += ["- `edl-start.json` has the head of the cut list: copy it to `edl.json` and put your takes, packages and "
              "overlays in.", f"- Follow card for this look: `{{PACKAGE}}/{THEMES[theme]['follow']}`", "", "## Read and look at", ""]
    for rec in recs:
        adir = show / "analysis" / rec["id"]
        lines.append(f"- **{rec['id']}** ({rec['kind']}, {rec['frames']} frames): `{adir / REPORTS[rec['kind']][2]}`")
        lines += [f"  - `{p}`" for sub in ("sheets", "cards") for p in sorted((adir / sub).glob("*"))]
    if media:
        lines += ["", "## Submitted media", "", media]
    if failed:
        lines += ["", "## Failed: run these yourself", ""]
        for cmd, tail in failed:
            lines += [f"```\n{by_hand(cmd)}\n```", f"It ended with:\n```\n{tail}\n```"]
    return "\n".join(lines) + "\n"


def analyzed_already(folder, kind):
    """Whether an earlier run finished this recording's analysis: the report is written last, after whole JSON."""
    _, data, text = REPORTS[kind]
    try:
        json.loads((folder / data).read_text())
    except (OSError, ValueError):
        return False
    return (folder / text).exists()


def prep(job, run=run_script, green=is_green_show):
    job = Path(job)
    brief = json.loads((job / "brief.json").read_text())
    show = Path(brief["showDir"])
    data = json.loads(Path(brief["recordings"]).read_text())
    recs, logs, failed = data["recordings"], show / "check" / "logs", []
    os.environ["INFOCUS_PACKAGE"] = brief["packageDir"]
    write_status(job, "analyze", "Reading the recordings: picture, sound and what's said")

    def step(cmd, name):
        log = str(logs / f"{name}.log")
        if run(cmd, log):
            failed.append((cmd, Path(log).read_text(errors="replace")[-LOG_TAIL:].strip()))
            return ""
        return Path(log).read_text(errors="replace").strip()

    def analyses():                                       # two at a time: they share the GPU and whisper
        todo = [rec for rec in recs if not analyzed_already(show / "analysis" / rec["id"], rec["kind"])]
        with ThreadPoolExecutor(2) as pair:
            list(pair.map(lambda rec: step(analyze_command(brief, rec), f"analyze-{rec['id']}"), todo))

    def media():
        if not brief.get("submissions"):
            return ""
        return step([sys.executable, os.path.join(SCRIPTS, "announcement_media.py"), "fetch", str(job / "brief.json"),
                     str(show / "analysis" / "media")], "media")

    with ThreadPoolExecutor(3) as pool:
        analyzed, fetched, looked = pool.submit(analyses), pool.submit(media), pool.submit(green, recs)
    analyzed.result()
    theme, note = theme_for(brief)
    is_green = looked.result()
    recomposite = bool(brief.get("recomposite")) or is_green
    (show / "analysis").mkdir(exist_ok=True)
    (show / "edl-start.json").write_text(json.dumps(starting_edl(brief, data, theme, recomposite), indent=1))
    (show / "analysis" / "prep.md").write_text(report(brief, recs, theme, note, recomposite, is_green, failed, fetched.result()))
    print(f"prepared {len(recs)} recording(s); {len(failed)} step(s) failed; see {show / 'analysis' / 'prep.md'}")
    return 1 if failed else 0


def main(argv):
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    return prep(argv[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
