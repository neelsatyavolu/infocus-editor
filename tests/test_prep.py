"""prep.py: the analysis and the facts of a show, before the agent starts. The step scripts are faked."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import prep  # noqa: E402


@pytest.fixture(autouse=True)
def own_environment(monkeypatch):
    """The scripts set these for the steps they start; keep them out of the other tests."""
    monkeypatch.setenv("INFOCUS_PACKAGE", "")
    monkeypatch.setenv("INFOCUS_THEME", "")


@pytest.fixture
def job(tmp_path):
    pkg = tmp_path / "pkg"
    for rel in ("03 Intro & Outro/InFocus Intro 2026.mp4", "Themes/Christmas/03 Intro & Outro/InFocus Intro Christmas 2026.mp4"):
        (pkg / rel).parent.mkdir(parents=True, exist_ok=True)
        (pkg / rel).touch()
    show = tmp_path / "job" / "show"
    show.mkdir(parents=True)
    (tmp_path / "pkg1.mp4").touch()
    recs = [{"id": "r1", "kind": "multicam", "frames": 900, "files": [{"path": "/a.mov", "role": "M", "offsetFrames": 0}]},
            {"id": "r2", "kind": "program", "frames": 900, "files": [{"path": "/b.mov", "role": "program", "offsetFrames": 0}]}]
    (show / "recordings.json").write_text(json.dumps({"fps": "60000/1001", "recordings": recs}))
    brief = {"kind": "edit", "showDate": "2027-01-20", "version": 1, "showDir": str(show), "packageDir": str(pkg),
             "recordings": str(show / "recordings.json"), "submissions": [{"text": "x", "mediaLink": None}],
             "packages": [{"title": "Ice", "localPath": str(tmp_path / "pkg1.mp4"), "toss": None}],
             "recomposite": False, "intros": {}}
    (show.parent / "brief.json").write_text(json.dumps(brief))
    return show.parent


def change(job, **fields):
    path = job / "brief.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **fields}))


def runner(calls, crash=()):
    def run(cmd, log):
        name = next(Path(c).stem for c in cmd if c.endswith(".py"))
        calls.append((name, cmd))
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        Path(log).write_text("no such codec\n" if name in crash else "ok\n")
        return 1 if name in crash else 0
    return run


def start(job):
    return json.loads((job / "show/edl-start.json").read_text())


def test_every_recording_is_analyzed_with_the_script_for_its_kind(job):
    calls = []
    assert prep.prep(job, run=runner(calls), green=lambda recs: False) == 0
    assert sorted(n for n, _ in calls) == ["analyze", "analyze_cameras", "announcement_media"]
    assert next(c for n, c in calls if n == "analyze_cameras")[-1] == "r1"


def test_the_starting_cut_list_has_everything_that_is_not_a_judgment(job):
    prep.prep(job, run=runner([]), green=lambda recs: False)
    edl = start(job)
    assert edl["show"] == "InFocus Show 01-20-2027" and edl["fps"] == "60000/1001"
    assert [r["id"] for r in edl["recordings"]] == ["r1", "r2"]
    assert [s["id"] for s in edl["segments"]] == ["intro", "package_1", "outro"]
    assert edl["segments"][0]["path"] == "{PACKAGE}/03 Intro & Outro/InFocus Intro 2026.mp4"
    assert "theme" not in edl and "recomposite" not in edl


def test_a_december_show_gets_the_christmas_look(job):
    change(job, showDate="2026-12-09")
    prep.prep(job, run=runner([]), green=lambda recs: False)
    edl = start(job)
    assert edl["theme"] == "christmas" and "Christmas" in edl["segments"][0]["path"]


def test_a_theme_that_is_not_installed_falls_back_and_says_so(job):
    change(job, showDate="2026-10-30")
    prep.prep(job, run=runner([]), green=lambda recs: False)
    assert start(job)["theme"] == ""
    assert "halloween" in (job / "show/analysis/prep.md").read_text().lower()


@pytest.mark.parametrize("ticked, green, on", [(True, False, True), (False, True, True), (False, False, False)])
def test_recomposite_is_on_for_the_checkbox_or_a_green_screen(job, ticked, green, on):
    change(job, recomposite=ticked)
    prep.prep(job, run=runner([]), green=lambda recs: green)
    assert start(job).get("recomposite", False) is on


def test_a_failed_analysis_is_reported_with_the_command_and_the_rest_still_runs(job):
    calls = []
    assert prep.prep(job, run=runner(calls, crash=("analyze_cameras",)), green=lambda recs: False) == 1
    text = (job / "show/analysis/prep.md").read_text()
    assert "no such codec" in text and "analyze_cameras.py" in text
    assert "analyze" in [n for n, _ in calls] and (job / "show/edl-start.json").exists()


def test_a_second_run_keeps_a_finished_analysis(job):
    prep.prep(job, run=runner([]), green=lambda recs: False)
    for rid, name, text in (("r1", "multicam.json", "multicam.md"), ("r2", "analysis.json", "report.md")):
        (job / f"show/analysis/{rid}").mkdir(parents=True, exist_ok=True)
        (job / f"show/analysis/{rid}/{name}").write_text("{}")
        (job / f"show/analysis/{rid}/{text}").write_text("done")
    calls = []
    prep.prep(job, run=runner(calls), green=lambda recs: False)
    assert "analyze" not in [n for n, _ in calls] and "analyze_cameras" not in [n for n, _ in calls]


@pytest.mark.parametrize("data, text", [("{", "done"), ("{}", None)])
def test_an_analysis_that_was_cut_off_is_done_again(job, data, text):
    (job / "show/analysis/r2").mkdir(parents=True)
    (job / "show/analysis/r2/analysis.json").write_text(data)
    if text:
        (job / "show/analysis/r2/report.md").write_text(text)
    calls = []
    prep.prep(job, run=runner(calls), green=lambda recs: False)
    assert "analyze" in [n for n, _ in calls]
