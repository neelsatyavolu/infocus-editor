"""produce.py: everything after the cut list, in one resumable command. The step scripts are faked here (each writes
its output file); bench/replay.py runs the real ones on real shows."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import produce  # noqa: E402

INTRO = "{PACKAGE}/03 Intro & Outro/InFocus Intro 2026.mp4"
OUTRO = "{PACKAGE}/03 Intro & Outro/InFocus Outro 2026.mp4"


@pytest.fixture(autouse=True)
def own_environment(monkeypatch):
    """The scripts set these for the steps they start; keep them out of the other tests."""
    monkeypatch.setenv("INFOCUS_PACKAGE", "")
    monkeypatch.setenv("INFOCUS_THEME", "")


@pytest.fixture
def job(tmp_path):
    pkg = tmp_path / "pkg"
    for rel in (INTRO, OUTRO):
        p = Path(rel.replace("{PACKAGE}", str(pkg)))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
    (tmp_path / "cam.mov").touch()
    show = tmp_path / "job" / "show"
    show.mkdir(parents=True)
    cams = [{"path": str(tmp_path / "cam.mov"), "role": r, "offsetFrames": 0} for r in "MLR"]
    edl = {"show": "InFocus Show 01-02-2026", "fps": "60000/1001", "package": str(pkg),
           "recordings": [{"id": "r1", "kind": "multicam", "frames": 9000, "files": cams}],
           "segments": [{"id": "intro", "kind": "file", "path": INTRO},
                        {"id": "open", "kind": "source", "recording": "r1", "cam": "M", "in": 100, "out": 600},
                        {"id": "club", "kind": "source", "recording": "r1", "cam": "L", "in": 600, "out": 1200,
                         "card": {"title": "Club", "points": ["Today"]}},
                        {"id": "game", "kind": "source", "recording": "r1", "cam": "R", "in": 1200, "out": 1900,
                         "card": {"title": "Game", "points": ["Friday"]}},
                        {"id": "outro", "kind": "file", "path": OUTRO}],
           "overlays": [{"id": "dual", "recording": "r1", "at": 160, "render": {"type": "dual", "duration": 5000}}]}
    (show / "edl.json").write_text(json.dumps(edl))
    (show.parent / "brief.json").write_text(json.dumps(
        {"kind": "edit", "version": 1, "output": str(show.parent / "out/v1.mp4"), "poster": str(show.parent / "out/v1.jpg"),
         "showDir": str(show)}))
    return show.parent


class Fake:
    """Runs no script: records each command and writes the files the real step would."""

    def __init__(self, job, failures=(), crash=None):
        self.show, self.calls, self.failures, self.crash = job / "show", [], list(failures), crash

    def __call__(self, cmd, log):
        name = next(Path(c).stem for c in cmd if c.endswith((".py", ".mjs")))
        only = cmd[cmd.index("--only") + 1] if "--only" in cmd else None
        self.calls.append((name, only))
        if name == self.crash:
            Path(log).parent.mkdir(parents=True, exist_ok=True)
            Path(log).write_text("boom: the disk is full\n")
            return 1
        edl = json.loads((self.show / "edl.json").read_text())
        if name == "render_graphics":
            for i in only.split(","):
                suffix = ".mov" if i == "dual" else " - Monitor.mov"
                self.touch(f"Graphics/{i}{suffix}")
        elif name == "foreground":
            self.touch(f"Foreground/{only} - Foreground.mov")
        elif name == "master_audio":
            segs = [{"id": s["id"], "reached": True, "clipped_pct": 0} for s in edl["segments"]]
            self.touch("Audio/levels.json", json.dumps({"segments": segs}))
        elif name == "build_ffmpeg":
            self.touch(cmd[cmd.index("--output") + 1])
            self.touch("layout.json", json.dumps({"segments": []}))
        elif name == "verify_render":
            self.touch("check/verify.json", json.dumps(
                {"pass": not self.failures, "failures": self.failures, "loudness": [{"segment": "open", "peak": -6.0, "ok": True}]}))
            return 1 if self.failures else 0
        elif name == "poster_pick":
            self.touch("check/poster/candidates.json", json.dumps([{"seconds": 5.5}, {"seconds": 6.5}]))
        elif name == "poster":
            self.touch(cmd[-1])
        return 0

    def touch(self, rel, text="x"):
        p = self.show / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)

    def names(self):
        return [n for n, _ in self.calls]


def edit(job, change):
    path = job / "show/edl.json"
    edl = json.loads(path.read_text())
    change(edl)
    path.write_text(json.dumps(edl))


def test_a_first_run_makes_everything_in_order(job):
    fake = Fake(job)
    assert produce.produce(job, run=fake) == 0
    names = fake.names()
    assert sorted(i for n, i in fake.calls if n == "foreground") == ["club", "game"]
    assert names.index("build_ffmpeg") > max(names.index(n) for n in ("render_graphics", "foreground", "master_audio"))
    assert set(names[names.index("build_ffmpeg") + 1:]) == {"check_render", "verify_render", "poster_pick"}
    assert json.loads((job / "show/check/produce.json").read_text())["pass"] is True


def test_a_second_run_with_nothing_changed_only_repeats_the_checks(job):
    produce.produce(job, run=Fake(job))
    again = Fake(job)
    assert produce.produce(job, run=again) == 0
    assert not {"render_graphics", "foreground", "master_audio", "build_ffmpeg"} & set(again.names())


def test_a_changed_card_redoes_only_that_card_and_the_build(job):
    produce.produce(job, run=Fake(job))
    edit(job, lambda e: e["segments"][2]["card"].update(points=["Tomorrow"]))
    fake = Fake(job)
    produce.produce(job, run=fake)
    assert ("render_graphics", "club") in fake.calls and "build_ffmpeg" in fake.names()
    assert not {"foreground", "master_audio"} & set(fake.names())


def test_a_moved_take_redoes_its_card_foreground_and_audio(job):
    produce.produce(job, run=Fake(job))
    edit(job, lambda e: e["segments"][3].update(out=1950))
    fake = Fake(job)
    produce.produce(job, run=fake)
    assert [c for c in fake.calls if c[0] == "foreground"] == [("foreground", "game")]
    assert ("render_graphics", "game") in fake.calls and "master_audio" in fake.names()


def test_a_step_that_was_cut_off_is_done_again(job):
    assert produce.produce(job, run=Fake(job, crash="foreground")) == 2
    Fake(job).touch("Foreground/club - Foreground.mov")            # a half-written file from the killed run
    fake = Fake(job)
    assert produce.produce(job, run=fake) == 0
    assert ("foreground", "club") in fake.calls and "render_graphics" not in fake.names()


def test_a_crashed_step_is_named_with_the_end_of_its_log(job, capsys):
    fake = Fake(job, crash="render_graphics")
    assert produce.produce(job, run=fake) == 2
    out = capsys.readouterr().out
    assert "render_graphics" in out and "the disk is full" in out and "build_ffmpeg" not in fake.names()


def test_a_cut_list_mistake_stops_before_anything_renders(job, capsys):
    edit(job, lambda e: e["segments"][1].update(out=120))           # a 0.3 s shot
    fake = Fake(job)
    assert produce.produce(job, run=fake) == 1
    assert fake.calls == [] and "shot_length" in capsys.readouterr().out


@pytest.mark.parametrize("change, said", [
    (lambda e: e["segments"][2].pop("card"), "club"),
    (lambda e: e["segments"][3].update(id="club"), "twice"),
    (lambda e: e["segments"][1].update(out=50), "open"),
    (lambda e: e["segments"][1].update(cam="X"), "open"),
    (lambda e: e["segments"].insert(2, {"id": "pkg", "kind": "file", "path": "/nowhere/p.mp4"}), "/nowhere/p.mp4"),
    (lambda e: e["overlays"][0].update(at=5000), "dual"),
])
def test_other_cut_list_mistakes_are_caught_first(job, capsys, change, said):
    edit(job, change)
    fake = Fake(job)
    assert produce.produce(job, run=fake) == 1
    assert fake.calls == [] and said in capsys.readouterr().out


def test_failed_checks_are_reported_and_exit_1(job, capsys):
    bad = {"rule": "audio", "ruleNumber": 6, "segment": "open", "detail": "peak is -9"}
    assert produce.produce(job, run=Fake(job, failures=[bad])) == 1
    assert "peak is -9" in capsys.readouterr().out


def test_finish_writes_the_poster_and_a_valid_result(job):
    produce.produce(job, run=Fake(job))
    (job / "show/decisions.json").write_text(json.dumps([{"kind": "name", "detail": "Used the roster name",
                                                          "flagged": False}]))
    fake = Fake(job)
    assert produce.finish(job, poster=2, reply=None, run=fake) == 0
    result = json.loads((job / "result.json").read_text())
    assert ("poster", None) in fake.calls
    assert result["checks"] == {"coversClean": True, "loudness": [{"segment": "open", "peak": -6.0, "ok": True}], "failures": []}
    assert result["needsReview"] is False and result["decisions"][0]["kind"] == "name"
    import jsonschema
    schema = json.loads((Path(__file__).parent / "result.schema.json").read_text())
    jsonschema.validate(result, schema)


def test_finish_flags_what_the_scripts_flagged(job):
    produce.produce(job, run=Fake(job))
    report = job / "show/check/produce.json"
    data = json.loads(report.read_text())
    report.write_text(json.dumps({**data, "decisions": [{"kind": "other", "detail": "Take 'x' kept its picture",
                                                         "flagged": True}]}))
    produce.finish(job, poster=1, reply="Changed it.", run=Fake(job))
    result = json.loads((job / "result.json").read_text())
    assert result["needsReview"] is True and result["reply"] == "Changed it."


# ---- from the v0.3.0 review ----


def edit(job, change):
    path = job / "show/edl.json"
    edl = json.loads(path.read_text())
    change(edl)
    path.write_text(json.dumps(edl))


def names(fake):
    return [n for n, _ in fake.calls]


def test_a_cut_in_speech_stops_unless_told_to_go_on(job, monkeypatch):
    monkeypatch.setattr(produce.edl_check, "rule_cut_in_speech", lambda edl, show: [produce.edl_check.problem("mid-word")])
    fake = Fake(job)
    assert produce.produce(job, fake) == 1 and not fake.calls
    assert produce.produce(job, fake, anyway=True) == 0


def test_a_crash_after_a_pass_cant_be_finished_as_a_pass(job):
    assert produce.produce(job, Fake(job)) == 0
    edit(job, lambda e: e["segments"][2]["card"].update(title="Chess Club"))
    assert produce.produce(job, Fake(job, crash="render_graphics")) == 2
    assert produce.finish(job, None, None, Fake(job), seconds=5) == 0
    result = json.loads((job / "result.json").read_text())
    assert result["needsReview"] and not result["checks"]["coversClean"]
    assert "isn't in this video" in result["checks"]["failures"][0]["detail"]


def test_a_refused_change_after_a_pass_cant_be_finished_as_a_pass(job):
    assert produce.produce(job, Fake(job)) == 0
    edit(job, lambda e: e["segments"][1].update(out=50))
    assert produce.produce(job, Fake(job)) == 1
    produce.finish(job, None, None, Fake(job), seconds=5)
    assert json.loads((job / "result.json").read_text())["needsReview"]


def test_a_verifier_that_crashes_isnt_the_last_verdict(job):
    assert produce.produce(job, Fake(job)) == 0
    assert produce.produce(job, Fake(job, crash="verify_render")) == 2


def test_a_picture_made_again_under_the_same_name_remakes_its_card(job):
    qr = job / "qr.png"
    qr.write_bytes(b"wrong link")
    edit(job, lambda e: e["segments"][2]["card"].update(image=str(qr)))
    assert produce.produce(job, Fake(job)) == 0
    qr.write_bytes(b"right link")
    fake = Fake(job)
    produce.produce(job, fake)
    assert ("render_graphics", "club") in fake.calls and "build_ffmpeg" in names(fake)


def test_going_back_after_a_step_died_remakes_what_it_was_writing(job):
    assert produce.produce(job, Fake(job)) == 0
    before = (job / "show/edl.json").read_text()
    edit(job, lambda e: e["segments"][1].update(out=580))
    produce.produce(job, Fake(job, crash="master_audio"))
    (job / "show/edl.json").write_text(before)
    fake = Fake(job)
    assert produce.produce(job, fake) == 0 and "master_audio" in names(fake)


def test_a_card_on_the_two_shot_is_refused(job):
    edit(job, lambda e: e["segments"][1].update(card={"title": "Hello"}))
    fake = Fake(job)
    assert produce.produce(job, fake) == 1 and not fake.calls


def test_a_crash_in_the_cut_list_check_cant_be_finished_as_a_pass(job, monkeypatch):
    produce.produce(job, run=Fake(job))
    monkeypatch.setattr(produce.edl_check, "check", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        produce.produce(job, run=Fake(job))
    assert json.loads((job / "show/check/produce.json").read_text())["pass"] is False


def test_new_graphics_templates_remake_the_graphics(job):
    produce.produce(job, run=Fake(job))
    source = Path(json.loads((job / "show/edl.json").read_text())["package"]) / "_Working Files/Graphics Source"
    source.mkdir(parents=True)
    (source / ".graphics-version").write_text("abc123")
    fake = Fake(job)
    produce.produce(job, run=fake)
    assert "render_graphics" in fake.names() and "build_ffmpeg" in fake.names()


def test_a_new_intro_under_the_same_name_remakes_the_sound_and_the_video(job):
    produce.produce(job, run=Fake(job))
    intro = Path(INTRO.replace("{PACKAGE}", json.loads((job / "show/edl.json").read_text())["package"]))
    intro.write_text("new music")
    fake = Fake(job)
    produce.produce(job, run=fake)
    assert "master_audio" in fake.names() and "build_ffmpeg" in fake.names()


class Set(Fake):
    """A Fake whose recomposite.py writes clips and a plan, like the real one; `stop` dies before the plan."""

    def __init__(self, job, stop=False, abandoned=None):
        super().__init__(job)
        self.stop, self.abandoned = stop, abandoned

    def __call__(self, cmd, log):
        code = super().__call__(cmd, log)
        if any(c.endswith("recomposite.py") for c in cmd):       # (the sound is made at the same time: not calls[-1])
            from common import take_signature
            edl = json.loads((self.show / "edl.json").read_text())
            only = cmd[cmd.index("--only") + 1] if "--only" in cmd else None
            path = self.show / "Recomposite/plan.json"
            old = json.loads(path.read_text())["takes"] if only and path.exists() else []
            ids = only.split(",") if only else None
            takes = [s for s in edl["segments"] if s["kind"] == "source" and (ids is None or s["id"] in ids)]
            for s in takes:
                self.touch(f"Recomposite/{s['id']} - Recomposite.mov")
            if self.stop:
                Path(log).parent.mkdir(parents=True, exist_ok=True)
                Path(log).write_text("killed")
                return 1
            status = "fallback" if self.abandoned else "recomposited"
            self.touch("Recomposite/plan.json", json.dumps({"abandoned": self.abandoned, "takes": [
                t for t in old if t["id"] not in {s["id"] for s in takes}] + [
                {"id": s["id"], "status": status, "source": take_signature(str(self.show), edl, s)} for s in takes]}))
        return code


def recomposited(job, **kw):
    fake = Set(job, **kw)
    produce.produce(job, run=fake)
    return [only for name, only in fake.calls if name == "recomposite"]


def test_set_takes_are_made_once_and_only_the_changed_one_again(job):
    edit(job, lambda e: e.update(recomposite=True))
    assert recomposited(job) == [None]
    assert recomposited(job) == []
    edit(job, lambda e: e["segments"][1].update(seat={"scale": 1.0, "x": 0, "y": 5}))
    assert recomposited(job) == ["open"]


def test_a_set_take_whose_run_died_is_made_again_even_when_the_change_is_undone(job):
    edit(job, lambda e: e.update(recomposite=True))
    recomposited(job)
    edit(job, lambda e: e["segments"][1].update(seat={"scale": 1.0, "x": 0, "y": 5}))
    recomposited(job, stop=True)
    edit(job, lambda e: e["segments"][1].pop("seat"))
    assert recomposited(job) == ["open"]


def test_set_takes_are_made_again_after_an_editor_update(job, monkeypatch):
    edit(job, lambda e: e.update(recomposite=True))
    recomposited(job)
    monkeypatch.setattr(produce, "scripts_version", lambda: "newer")
    assert recomposited(job) == [None]


def test_a_set_pass_given_up_on_is_tried_again_only_when_something_changed(job):
    edit(job, lambda e: e.update(recomposite=True))
    assert recomposited(job, abandoned="too slow") == [None]
    assert recomposited(job) == []
    edit(job, lambda e: e["segments"][1].update(seat={"scale": 1.0, "x": 0, "y": 5}))
    assert recomposited(job) == [None]                        # all of it: one take alone can't join a pass given up on


def test_a_set_take_has_its_card_in_it_so_a_new_card_makes_it_again(job):
    edit(job, lambda e: e.update(recomposite=True))
    recomposited(job)
    source = Path(json.loads((job / "show/edl.json").read_text())["package"]) / "_Working Files/Graphics Source"
    source.mkdir(parents=True)
    (source / ".graphics-version").write_text("abc123")
    assert recomposited(job) == ["club,game"]


def test_a_set_take_is_made_again_when_its_camera_is_moved_in_time(job):
    edit(job, lambda e: e.update(recomposite=True))
    recomposited(job)
    edit(job, lambda e: e["recordings"][0]["files"][1].update(offsetFrames=12))
    assert recomposited(job) == ["club"]


def test_a_set_take_missing_from_the_plan_is_made_again(job):
    edit(job, lambda e: e.update(recomposite=True))
    recomposited(job)
    plan = job / "show/Recomposite/plan.json"
    was = json.loads(plan.read_text())
    plan.write_text(json.dumps({**was, "takes": [t for t in was["takes"] if t["id"] != "game"]}))
    assert recomposited(job) == ["game"]


def test_producers_are_told_about_a_dead_microphone_channel(job):
    levels = job / "show/Audio/levels.json"
    levels.parent.mkdir(parents=True)
    levels.write_text(json.dumps({"segments": [{"id": "open", "wiring": "channel 2 is dead"}]}))
    said = [str(d) for d in produce.script_decisions(job / "show", json.loads((job / "show/edl.json").read_text()))]
    assert any("channel 2 is dead" in s and "open" in s for s in said)


def test_a_flub_let_through_still_fails_the_edit(job, monkeypatch):
    monkeypatch.setattr(produce.relisten, "check", lambda *a: ["take 'open' may have a mistake left in it"])
    assert produce.produce(job, run=Fake(job)) == 1
    assert not (job / "out/v1.mp4").exists()
    assert produce.produce(job, run=Fake(job), anyway=True) == 1
    report = json.loads((job / "show/check/produce.json").read_text())
    assert not report["pass"] and "mistake left in it" in report["failures"][-1]["detail"]


def test_a_broken_decisions_file_stops_the_finish(job, capsys):
    """Read as empty, it would lose what the editor flagged and the edit would skip review."""
    produce.produce(job, run=Fake(job))
    (job / "show/decisions.json").write_text('[{"kind": "name", "detail": "not sure", "flagged": true}')
    assert produce.finish(job, None, None, run=Fake(job), seconds=3) == 2
    assert "decisions.json" in capsys.readouterr().out
    assert not (job / "result.json").exists()


def test_a_set_take_is_made_again_when_a_graphic_over_it_is(job):
    def cover(e):
        e.update(recomposite=True)
        e["overlays"][0].update(covers=[160, 400])
    edit(job, cover)
    assert recomposited(job) == [None]
    produce.produce(job, run=Set(job))
    assert recomposited(job) == []
    source = Path(json.loads((job / "show/edl.json").read_text())["package"]) / "_Working Files/Graphics Source"
    source.mkdir(parents=True)
    (source / ".graphics-version").write_text("abc123")
    again, = recomposited(job)
    assert again is None or "open" in again.split(",")


def test_a_short_name_let_through_still_fails_the_edit(job):
    brief = json.loads((job / "brief.json").read_text())
    (job / "brief.json").write_text(json.dumps({**brief, "roster": ["Om Rajan"]}))
    edit(job, lambda e: e["overlays"][0]["render"].update(name1="Om"))
    assert produce.produce(job, run=Fake(job), anyway=True) == 1
    assert "Om Rajan" in json.loads((job / "show/check/produce.json").read_text())["failures"][-1]["detail"]


def test_a_take_that_couldnt_be_heard_goes_to_review(job, monkeypatch):
    monkeypatch.setattr(produce.relisten, "unheard", lambda *a: ["open"])
    produce.produce(job, run=Fake(job))
    made = json.loads((job / "show/check/produce.json").read_text())["decisions"]
    assert any(d["flagged"] and "'open'" in d["detail"] for d in made)
