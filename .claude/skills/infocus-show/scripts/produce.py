"""Everything after the cut list, in one command: graphics, anchor mattes or re-composite, audio, build, checks and
poster candidates, in parallel where they can be.

    uv run --with numpy --with opencv-python --with pillow --with soundfile python produce.py <job_dir>
    uv run --with numpy --with opencv-python --with pillow --with soundfile python produce.py <job_dir> --finish \\
      --poster <candidate number> [--reply "<what changed, for a fix>"]

The first form reads show/edl.json and makes brief.output. It checks the cut list first and stops in a second when
that has a mistake. Run it again after any change to edl.json: a step whose inputs are the same isn't repeated, and a
step that was cut off is. It prints a line per step, then what failed and which images to look at.
--anyway renders a cut list that breaks a rule it can still be rendered with (a cut in speech, a short shot); the
render's checks fail for it and the edit stops at review.
Exit 0 = the render passed every check, 1 = the cut list or the render failed one, 2 = a step crashed.

The second form writes the poster and result.json from show/decisions.json, the checks and what the scripts flagged.
"""
import contextlib
import fcntl
import functools
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edl_check  # noqa: E402
import relisten  # noqa: E402
from common import (SCRIPTS, card_file, card_segments, expand, foreground_file, load_edl, overlay_file,  # noqa: E402
                    package_dir, recomposite_file, recomposite_on, recomposited_takes, segment_audio, segment_source,
                    slate_file, stale_takes, take_signature, theme_name)
from progress import write_status  # noqa: E402

FOREGROUNDS = 3                               # anchor mattes made side by side
LOG_TAIL = 1200
KINDS = ("name", "typo", "take", "package", "fixup", "card_written", "card_mismatch", "card_media", "lyrics", "other")
MAX_DECISIONS, MAX_DETAIL = 50, 300


class StepFailed(Exception):
    pass


def run_script(cmd, log):
    """Run one step with its output in `log`; returns the exit code."""
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "w") as f:
        return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT).returncode


@functools.lru_cache(1)
def scripts_version():
    """Changes when any script does: a job resumed after an editor update makes its outputs again."""
    files = sorted(p for p in Path(SCRIPTS).iterdir() if p.suffix in (".py", ".mjs", ".swift"))
    return hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest()[:16]


def signature(*parts):
    return hashlib.sha256(json.dumps([scripts_version(), *parts], sort_keys=True, default=str).encode()).hexdigest()[:16]


class Steps:
    """Runs step scripts and remembers what each output was made from (show/check/steps.json)."""

    def __init__(self, show, run):
        self.show, self.run = Path(show), run
        self.path = self.show / "check" / "steps.json"
        self.lock = threading.Lock()
        self.seconds = {}
        try:
            self.made = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.made = {}

    def done(self, key, sig, *outputs):
        return self.made.get(key) == sig and all(os.path.exists(o) for o in outputs)

    def forget(self, *keys):
        """Before a step overwrites its outputs: if it dies halfway, they count as made from nothing."""
        self.remember({k: None for k in keys if k in self.made})

    def remember(self, sigs):
        with self.lock:
            self.made = {**self.made, **sigs}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.made, indent=1))
            os.replace(tmp, self.path)

    def script(self, name, *args, ok=(0,), label=None):
        label = label or Path(name).stem
        log = self.show / "check" / "logs" / f"{label.replace(' ', '-')}.log"
        head = ["node"] if name.endswith(".mjs") else [sys.executable]
        started = time.monotonic()
        code = self.run([*head, os.path.join(SCRIPTS, name), *map(str, args)], str(log))
        took = time.monotonic() - started
        with self.lock:
            self.seconds[label] = round(took, 1)
        if code not in ok:
            tail = log.read_text(errors="replace")[-LOG_TAIL:].strip() if log.exists() else ""
            raise StepFailed(f"{label} failed (exit {code}); the end of {log}:\n{tail}")
        print(f"{label}: {took:.0f} s", flush=True)
        return code


# ---------- the steps ----------

def version(path):
    """Changes when a file is replaced under the same name (the intros and the Graphics Source update in place)."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_size, info.st_mtime_ns]


def graphics(steps, edl):
    source = os.path.join(package_dir(edl), "_Working Files", "Graphics Source")
    look = [package_dir(edl), theme_name(edl), edl["fps"], version(os.path.join(source, ".graphics-version")),
            version(os.path.join(source, "graphics.html"))]
    want = {}
    for seg in card_segments(edl):
        want[seg["id"]] = (signature("card", look, seg["card"], image_version(edl, seg), seg["out"] - seg["in"]), card_file(steps.show, seg))
    for seg in edl["segments"]:
        if seg["kind"] == "placeholder":
            want[seg["id"]] = (signature("slate", look, seg), slate_file(steps.show, seg))
    for o in edl.get("overlays", []):
        if o.get("render"):
            want[o["id"]] = (signature("overlay", look, o["render"], o.get("fps")), overlay_file(steps.show, o, edl))
    todo = {i: sig for i, (sig, out) in want.items() if not steps.done(f"graphic {i}", sig, out)}
    if todo:
        steps.forget(*(f"graphic {i}" for i in todo))
        steps.script("render_graphics.mjs", steps.show, "--only", ",".join(todo))
        steps.remember({f"graphic {i}": sig for i, sig in todo.items()})


def image_version(edl, seg):
    """The content of a card's picture: a QR code made again keeps its file name."""
    image = seg["card"].get("image")
    return hashlib.sha256(Path(expand(image, edl)).read_bytes()).hexdigest()[:16] if image else None


def foregrounds(steps, edl, segs):
    def one(seg):
        sig, out = signature("foreground", segment_source(edl, seg), seg["in"], seg["out"], seg["cam"]), \
            foreground_file(steps.show, seg)
        if not steps.done(f"foreground {seg['id']}", sig, out):
            steps.forget(f"foreground {seg['id']}")
            steps.script("foreground.py", steps.show, "--only", seg["id"], label=f"foreground {seg['id']}")
            steps.remember({f"foreground {seg['id']}": sig})
    with ThreadPoolExecutor(FOREGROUNDS) as pool:
        list(pool.map(one, segs))


def recomposite(steps, edl):
    # A take on the set has its card burned in, and is cut from its camera's file at that file's offset.
    # An old graphic is cut out of a take to the shape of the one that covers it.
    def made_from(s):
        sig = take_signature(steps.show, edl, s)
        return signature("set", sig, segment_source(edl, s), version(segment_source(edl, s)[0]), edl["fps"],
                         *(steps.made.get(f"graphic {i}") for i in (s["id"], *(c["id"] for c in sig["covers"]))),
                         *(version(expand(c["file"], edl)) for c in sig["covers"] if c["file"]))
    want = {s["id"]: made_from(s) for s in edl["segments"] if s["kind"] == "source"}
    stale = {i for i, _ in stale_takes(steps.show, edl)}
    plan, redone = read(steps.show / "Recomposite" / "plan.json"), recomposited_takes(steps.show, edl)
    todo = [s["id"] for s in edl["segments"] if s["id"] in want and not (
        plan and s["id"] not in stale and steps.done(f"set {s['id']}", want[s["id"]], *([recomposite_file(steps.show, s)] if s["id"] in redone else [])))]
    if todo:
        every = len(todo) == len(want) or not plan or plan.get("abandoned")    # one take alone can't join a pass given up on
        todo = list(want) if every else todo
        steps.forget(*(f"set {i}" for i in todo))
        steps.script("recomposite.py", steps.show, *([] if every else ["--only", ",".join(todo)]))
        steps.remember({f"set {i}": want[i] for i in todo})
    kept = recomposited_takes(steps.show, edl)
    foregrounds(steps, edl, [s for s in card_segments(edl) if s["id"] not in kept])


def audio(steps, edl):
    parts = [[s["id"], s["kind"], s.get("in"), s.get("out"), s.get("path"), s.get("audio"),
              version(expand(s["path"], edl)) if s["kind"] == "file" else None,
              segment_audio(edl, s) if s["kind"] == "source" else None] for s in edl["segments"]]
    sig = signature("audio", parts, edl.get("audio"), edl["fps"], package_dir(edl))
    if not steps.done("audio", sig, steps.show / "Audio" / "levels.json"):
        steps.forget("audio")
        steps.script("master_audio.py", steps.show)
        steps.remember({"audio": sig})


def pictures(steps, edl):
    graphics(steps, edl)
    if recomposite_on(edl):
        recomposite(steps, edl)


def build(steps, edl, brief):
    made = {k: v for k, v in steps.made.items() if k.split()[0] in ("graphic", "foreground", "audio", "set")}
    plan = steps.show / "Recomposite" / "plan.json"
    fixes = sorted((str(p), p.stat().st_mtime) for p in (steps.show / "Graphics" / "fixes").glob("*"))
    sig = signature("build", edl, brief["output"], made, plan.stat().st_mtime if plan.exists() else None, fixes)
    if not steps.done("build", sig, brief["output"], steps.show / "layout.json"):
        steps.forget("build")
        steps.script("build_ffmpeg.py", steps.show, "--output", brief["output"], "--version", brief.get("version", 1))
        steps.remember({"build": sig})


def together(*jobs):
    """Run callables at the same time; when any fails, let the others finish, then raise the first failure."""
    with ThreadPoolExecutor(len(jobs)) as pool:
        futures = [pool.submit(j) for j in jobs]
    for f in futures:
        f.result()


# ---------- what the agent and the producers read ----------

def script_decisions(show, edl):
    """The decisions the scripts made: re-composite takes that need a look, and microphones that were too quiet or
    too hot."""
    out = []

    def add(detail, flagged):
        out.append({"kind": "other", "detail": detail[:MAX_DETAIL], "flagged": flagged})
    plan = read(show / "Recomposite" / "plan.json") if recomposite_on(edl) else None
    if plan:
        here = {s["id"] for s in edl["segments"]}
        for note in (plan.get("abandoned"), plan.get("flag")):
            if note:
                add(note, True)
        for t in plan.get("takes", []):
            if t["id"] in here and t.get("flag"):
                add(t["flag"], True)
            elif t["id"] in here and t.get("tight"):
                add(f"Take '{t['id']}' was framed tight, so the anchors sit a little low on the set.", False)
    for i in relisten.unheard(edl, str(show)):
        add(f"Take '{i}' couldn't be listened to again for mistakes: play it before it airs.", True)
    for s in (read(show / "Audio" / "levels.json") or {}).get("segments", []):
        if not s.get("reached", True):
            add(f"The sound of '{s['id']}' is nearly silent and couldn't be brought up to -6 dB.", True)
        if (s.get("clipped_pct") or 0) > 1:
            add(f"The anchors' mics were too loud at the board in '{s['id']}' ({s['clipped_pct']:.0f}% clipped, repaired): "
                "turn the gain down.", False)
        if s.get("wiring"):
            add(f"The anchors' sound in '{s['id']}' was repaired: {s['wiring']} in the recording. Check the cable at the "
                "board.", False)
    return out


def to_view(show, edl):
    images = [show / "check" / "segments.jpg", *sorted((show / "check").glob("covers_*.jpg")),
              show / "check" / "poster" / "candidates.jpg"]
    if recomposite_on(edl):
        cams = {}
        kept = recomposited_takes(show, edl)
        for s in edl["segments"]:
            if s["kind"] == "source" and s["id"] in kept:
                cams.setdefault(s["cam"], show / "Recomposite" / f"{s['id']}-after.jpg")
        images += cams.values()
    return [str(p) for p in images if p.exists()]


def read(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


# ---------- the two commands ----------

@contextlib.contextmanager
def one_at_a_time(show):
    """A shell that gave up waiting can leave the last run going: wait for it, then only do what it didn't."""
    path = show / "check" / "produce.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another produce.py is still working on this show; waiting for it", flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def produce(job, run=run_script, anyway=False):
    brief = read(Path(job) / "brief.json")
    with one_at_a_time(Path(brief["showDir"])):
        return produce_show(Path(job), brief, run, anyway)


def not_made(show, why):
    """Leave a failing report, so finishing now can't hand over the last run's pass for a cut list that changed."""
    save(show / "check" / "produce.json", {"pass": False, "loudness": [], "decisions": [], "view": [], "seconds": {}, "failures": [
        {"rule": "produce", "ruleNumber": 0, "detail": f"the last change to the edit isn't in this video: {why}"[:MAX_DETAIL]}]})


def produce_show(job, brief, run, anyway):
    show, started = Path(brief["showDir"]), time.monotonic()
    not_made(show, "the run was stopped")
    problems = edl_check.check(str(show), anyway)
    if problems:
        print("Fix edl.json first (nothing was rendered):")
        for p in problems:
            print(f"- {p['rule']}: {p['detail']}")
        not_made(show, problems[0]["detail"])
        return 1
    edl = load_edl(show)
    os.environ.update(INFOCUS_PACKAGE=package_dir(edl), INFOCUS_THEME=theme_name(edl))
    steps = Steps(show, run)
    try:
        write_status(job, "graphics", "Setting the anchors on the virtual set and making the graphics"
                     if recomposite_on(edl) else "Making the graphics, the anchor cut-outs and the sound")
        jobs = [lambda: pictures(steps, edl), lambda: audio(steps, edl)]
        if not recomposite_on(edl):
            jobs.append(lambda: foregrounds(steps, edl, card_segments(edl)))
        together(*jobs)
        write_status(job, "render", "Rendering the episode")
        build(steps, edl, brief)
        write_status(job, "check", "Checking the render")
        for old in (show / "check" / "verify.json", show / "check" / "poster" / "candidates.json"):
            old.unlink(missing_ok=True)                      # a check that crashes must not leave the last render's result
        together(lambda: steps.script("check_render.py", show, brief["output"]),
                 lambda: steps.script("verify_render.py", show, "--render", brief["output"], ok=(0, 1)),
                 lambda: steps.script("poster_pick.py", show, brief["output"], show / "check" / "poster", ok=(0, 1)))
        verdict = read(show / "check" / "verify.json")
        if verdict is None:
            raise StepFailed(f"verify_render crashed; see {show / 'check' / 'logs' / 'verify_render.log'}")
    except StepFailed as e:
        print(e)
        not_made(show, str(e).splitlines()[0])
        return 2
    # A flub or a short name let through with --anyway is no better for having been rendered.
    passed_over = [{**p, "ruleNumber": 14} for p in (edl_check.only_here(edl, str(show)) if anyway else [])]
    report = {"pass": bool(verdict["pass"]) and not passed_over, "failures": verdict["failures"] + passed_over,
              "loudness": verdict["loudness"], "decisions": script_decisions(show, edl), "view": to_view(show, edl), "seconds": steps.seconds}
    save(show / "check" / "produce.json", report)
    summarize(report, brief["output"], time.monotonic() - started)
    return 0 if report["pass"] else 1


def summarize(report, output, seconds):
    print(f"\n{'PASS' if report['pass'] else 'FAIL'}: {output} in {seconds / 60:.1f} min")
    for f in report["failures"]:
        print(f"- rule {f.get('ruleNumber')} {f.get('rule')}: {f['detail']}")
    for d in report["decisions"]:
        print(f"- {'flagged' if d['flagged'] else 'noted'} (goes in result.json by itself): {d['detail']}")
    print("Look at:\n" + "\n".join(f"  {p}" for p in report["view"]))


def clean_decisions(raw):
    out = [{"kind": d.get("kind") if d.get("kind") in KINDS else "other", "detail": str(d.get("detail") or "")[:MAX_DETAIL],
            "flagged": bool(d.get("flagged"))} for d in raw if isinstance(d, dict) and d.get("detail")]
    if len(out) > MAX_DECISIONS:                                     # never lose a flag to the limit
        keep = sorted(range(len(out)), key=lambda i: not out[i]["flagged"])[:MAX_DECISIONS]
        out = [out[i] for i in sorted(keep)]
    return out


def finish(job, poster, reply, run=run_script, seconds=None):
    job = Path(job)
    brief = read(job / "brief.json")
    show = Path(brief["showDir"])
    report = read(show / "check" / "produce.json")
    if not report or not os.path.exists(brief["output"]):
        print("There is no finished render to report. Run produce.py <job_dir>; if it can't make one, write result.json "
              "yourself with abort set to the reason.")
        return 2
    chosen = read(show / "decisions.json")
    if not isinstance(chosen, list) and (show / "decisions.json").exists():
        print(f"{show / 'decisions.json'} isn't a JSON list, so what it flags would be lost: fix it, then finish again.")
        return 2
    if seconds is None:
        picks = read(show / "check" / "poster" / "candidates.json") or []
        if not 1 <= (poster or 1) <= len(picks):
            print(f"There are {len(picks)} poster candidates; give --poster 1-{len(picks)}, or --poster-at <seconds>.")
            return 2
        seconds = picks[(poster or 1) - 1]["seconds"]
    try:
        Steps(show, run).script("poster.py", brief["output"], seconds, brief["poster"])
    except StepFailed as e:
        print(e)
        return 2
    decisions = clean_decisions((chosen or []) + report["decisions"])
    result = {"output": brief["output"], "poster": brief["poster"], "decisions": decisions,
              "checks": {"coversClean": report["pass"], "loudness": report["loudness"], "failures": report["failures"]},
              "needsReview": not report["pass"] or any(d["flagged"] for d in decisions), "reply": reply, "abort": None}
    save(job / "result.json", result)
    print(f"wrote {job / 'result.json'}: {len(decisions)} decisions, needsReview {result['needsReview']}")
    return 0


def option(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


def main(argv):
    if not argv or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    if "--finish" not in argv:
        return produce(argv[0], anyway="--anyway" in argv)
    at, number = option(argv, "--poster-at"), option(argv, "--poster")
    return finish(argv[0], int(number) if number else None, option(argv, "--reply"), seconds=float(at) if at else None)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
