"""Mistakes in edl.json that need no render to find, so produce.py can stop in a second instead of after ten minutes.

    uv run --with numpy --with opencv-python --with pillow --with soundfile python edl_check.py <show_dir>
Prints one line per problem; exit 0 = none, 1 = some.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import relisten  # noqa: E402
from common import SCREENS, expand, load_edl, recomposite_on, recording_of, recordings, segment_source  # noqa: E402
from verify_render import (load_analysis, recording_view, rule_cut_in_speech, rule_intro_outro,  # noqa: E402
                           rule_recording_range, rule_shot_length, rule_switcher_regions, source_segments)

KINDS = ("source", "file", "placeholder")

CAMS = {"M", "L", "R"}
SLIVER = 12                    # frames of another camera at a take's edge that can only be a miscounted cut


def problem(detail, rule="edl"):
    return {"rule": rule, "detail": detail}


NEEDS = {"source": {"in": int, "out": int}, "file": {"path": str}, "placeholder": {}}


def lacking(item, needs):
    """The fields of `needs` ({name: type}) that `item` doesn't have, or has as something else."""
    return [k for k, kind in needs.items() if not isinstance(item.get(k), kind) or isinstance(item.get(k), bool)]


def structure(edl):
    """Missing fields and files, unknown recordings and cameras, repeated ids, empty takes: anything the later rules
    assume."""
    if not isinstance(edl.get("segments"), list) or not edl.get("fps"):
        return [problem("edl.json needs `fps` and a list of `segments`")]
    out, seen = [], set()
    for item, needs in ([(s, NEEDS.get(s.get("kind"), {})) for s in edl["segments"]]
                        + [(o, {"at": int}) for o in edl.get("overlays", [])]):
        gone = lacking(item, needs)
        if gone:
            out.append(problem(f"{item.get('id')!r} needs `{'`, `'.join(gone)}`"))
    if out:
        return out
    for item in edl["segments"] + edl.get("overlays", []):
        if item.get("id") in seen or not item.get("id"):
            out.append(problem(f"id {item.get('id')!r} is missing or used twice: every segment and overlay needs its own"))
        seen.add(item.get("id"))
    for seg in edl["segments"]:
        if seg.get("kind") not in KINDS:
            out.append(problem(f"{seg['id']}: kind must be one of {', '.join(KINDS)}"))
        elif seg["kind"] == "file" and not os.path.isfile(expand(seg["path"], edl)):
            out.append(problem(f"{seg['id']}: no file at {seg['path']}"))
        elif seg["kind"] == "source":
            out += take(edl, seg)
    return out


def take(edl, seg):
    try:
        path, _ = segment_source(edl, seg)
    except RuntimeError as e:
        return [problem(str(e))]
    if not os.path.isfile(path):
        return [problem(f"{seg['id']}: no recording file at {path}")]
    if not 0 <= seg["in"] < seg["out"]:
        return [problem(f"{seg['id']}: out ({seg['out']}) must be after in ({seg['in']})")]
    if recomposite_on(edl) and not seg.get("cam"):
        return [problem(f"{seg['id']} needs `cam`: it's put on that camera's set")]
    if seg.get("card") and seg.get("cam") not in SCREENS:
        return [problem(f"{seg['id']} has a card but is on camera {seg.get('cam')}, which has no TV: use an L or R take, or no card")]
    if seg.get("cam") in SCREENS and not (seg.get("card") or {}).get("title"):
        return [problem(f"{seg['id']} is on the {seg['cam']} set but has no card: its TV would be empty")]
    image = (seg.get("card") or {}).get("image")
    if image and not os.path.isfile(expand(image, edl)):
        return [problem(f"{seg['id']}: no card image at {image}")]
    return []


def overlays(edl):
    out = []
    for o in edl.get("overlays", []):
        try:
            rid = recording_of(edl, o)["id"]
        except RuntimeError as e:
            out.append(problem(str(e)))
            continue
        if not any(recording_of(edl, s)["id"] == rid and s["in"] <= o["at"] < s["out"] for s in source_segments(edl)):
            out.append(problem(f"overlay {o['id']}: frame {o['at']} of {rid} is outside every chosen take"))
        if o.get("file") and not os.path.isfile(expand(o["file"], edl)):
            out.append(problem(f"overlay {o['id']}: no file at {o['file']}"))
    return out


def short_names(edl, roster):
    """Name bars that shorten a name on the class roster ("Ceci", "Ceci De Guzzi Cassago"): bars carry the full one."""
    out = []
    for o in edl.get("overlays", []):
        for key in ("name", "name1", "name2"):
            name = (o.get("render") or {}).get(key)
            if not name or name.casefold() in (r.casefold() for r in roster):
                continue
            full = [r for r in roster if shortens(name, r)]
            if len(full) == 1:
                out.append(problem(f"overlay {o['id']}: `{key}` is {name!r}, but the roster has {full[0]!r}: name bars use the "
                                   f"full roster name", "names"))
    return out


def shortens(name, full):
    """Every word of `name` is in `full`, or starts its first name ("Theo Williams" for Theodore Williams)."""
    words = full.casefold().split()
    return all(w in words or (len(w) > 1 and words[0].startswith(w)) for w in name.casefold().split())


def job_roster(show_dir):
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(show_dir)), "brief.json")) as f:
            return json.load(f).get("roster") or []
    except FileNotFoundError:                                        # a show cut by hand has no job around it
        return []


def camera_slivers(edl, analysis):
    """Program recording: takes that start just before, or end just after, a cut the switcher made: a frame or two of
    the other camera would show. The message has the exact frame to use."""
    out, shots, takes = [], analysis.get("shots", []), source_segments(edl)
    cuts = [(a["cam"], b["cam"], b["start"]) for a, b in zip(shots, shots[1:])
            if a["cam"] != b["cam"] and {a["cam"], b["cam"]} <= CAMS]
    segs = edl["segments"]
    before = {id(b): a for a, b in zip(segs, segs[1:]) if a["kind"] == b["kind"] == "source" and a["out"] == b["in"]}
    after = {id(a): b for a, b in zip(segs, segs[1:]) if id(b) in before}
    for old, new, cut in cuts:
        for s in takes:
            if 0 < cut - s["in"] <= SLIVER:
                use = f"in {cut}" if id(s) not in before else both(before[id(s)]["id"], s["id"], cut)
                out.append(problem(f"take '{s['id']}' starts {cut - s['in']} frame(s) before the switcher cut from "
                                   f"{old} to {new}: use {use}"))
            if 0 < s["out"] - cut <= SLIVER:
                use = f"out {cut}" if id(s) not in after else both(s["id"], after[id(s)]["id"], cut)
                out.append(problem(f"take '{s['id']}' ends {s['out'] - cut} frame(s) after the switcher cut from "
                                   f"{old} to {new}: use {use}"))
    return out


def both(first, second, cut):
    """Takes that carry straight on stay joined: moving one alone would open a gap."""
    return f"out {cut} for '{first}' and in {cut} for '{second}'"


def switcher(edl, show_dir):
    out = []
    used = {recording_of(edl, s)["id"] for s in source_segments(edl)}
    for rid, rec in recordings(edl).items():
        if rec["kind"] != "program" or rid not in used:
            continue
        try:
            view, analysis = recording_view(edl, rid), load_analysis(show_dir, edl, rid)
            out += rule_switcher_regions(view, analysis) + camera_slivers(view, analysis)
        except FileNotFoundError:
            out.append(problem(f"{rid} was never analyzed (no analysis/{rid}/analysis.json): run analyze.py on it"))
    return out


def check(show_dir, anyway=False):
    """Every problem found, worst first; the later rules only run on a cut list that holds together. `anyway` leaves
    out the ones a show can still be rendered with (verify_render.py will fail them, and the edit stops at review)."""
    try:
        edl = load_edl(show_dir)
    except FileNotFoundError:
        return [problem("there is no edl.json yet")]
    except json.JSONDecodeError as e:
        return [problem(f"edl.json isn't valid JSON: {e}")]
    found = structure(edl)
    if found:
        return found
    must = overlays(edl) + rule_recording_range(edl)
    if anyway:
        return must
    return (must + only_here(edl, show_dir) + rule_intro_outro(edl) + switcher(edl, show_dir) + rule_shot_length(edl)
            + rule_cut_in_speech(edl, show_dir))


def only_here(edl, show_dir):
    """The mistakes verify_render.py doesn't look for again: produce.py puts them in its report when it went on anyway."""
    return short_names(edl, job_roster(show_dir)) + [problem(p, "heard") for p in relisten.check(edl, show_dir)]


def main(argv):
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    found = check(argv[0])
    for p in found:
        print(f"{p['rule']}: {p['detail']}")
    print("edl.json looks right" if not found else f"{len(found)} problem(s) in edl.json")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
