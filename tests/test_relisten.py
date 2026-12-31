"""12-09-2026 on the studio Mac: the transcript tidied "Thanks... That does it. Oh, sorry. Thanks... That does it for
today's show" into one clean line, so the sign-off aired with the flub. Chosen takes are heard again on their own."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".claude/skills/infocus-show/scripts"))
import relisten  # noqa: E402

FPS = 60000 / 1001


@pytest.mark.parametrize("said, why", [
    ([(0, 2, "Thanks, Sam and Ian. That does it."), (3, 4, "Hmm."), (5, 7, "Thanks, Sam and Ian. That does it for today.")],
     "thanks sam and ian that does it"),
    ([(0, 1, "Scroll down."), (3, 5, "That does it for today's show.")], "scroll down"),
    ([(0, 3, "That does it, oh, sorry. That does it for today.")], "sorry"),
    ([(0, 4, "a trip to a mosque giving rise to giving rise to a lawsuit")], "giving rise to"),
])
def test_a_line_started_twice_or_crew_talk_is_a_flub(said, why):
    assert why in relisten.flub(said).lower()


@pytest.mark.parametrize("said", [
    [(0, 5, "The Hebrew University of Rome and the New School will be visiting."), (5, 9, "Rome is at 9 and the New School is at 10.")],
    [(0, 3, "What's your favorite?"), (3, 8, "I like milk tea boba from Boba Guys. Mine is matcha boba from Boba Guys.")],
    [(0, 6, "I'm sorry to hear that. Wait, are you going caroling?")],
    [],
])
def test_ordinary_announcements_and_banter_are_fine(said):
    assert relisten.flub(said) is None


@pytest.fixture
def show(tmp_path):
    (tmp_path / "analysis/r1").mkdir(parents=True)
    (tmp_path / "analysis/r1/audio16k.wav").touch()
    seg = {"id": "close", "kind": "source", "recording": "r1", "cam": "M", "in": 600, "out": 1200}
    edl = {"fps": "60000/1001", "recordings": [{"id": "r1", "kind": "multicam", "frames": 9000, "files": []}],
           "segments": [seg]}
    return tmp_path, edl, seg


def test_a_take_with_a_flub_is_refused_with_what_was_heard(show, monkeypatch):
    folder, edl, _ = show
    asked = []
    monkeypatch.setattr(relisten, "listen", lambda wav, a, b: asked.append((a, b)) or [(0, 1, "Scroll down."), (2, 4, "Good night.")])
    problem, = relisten.check(edl, str(folder))
    assert "close" in problem and "Scroll down. Good night." in problem and '"heard_ok": [600, 1200]' in problem
    assert asked == [(pytest.approx(600 / FPS), pytest.approx(1200 / FPS))]
    relisten.check(edl, str(folder))
    assert len(asked) == 1                                    # the same take isn't heard twice


def test_a_confirmed_take_passes_until_it_moves(show, monkeypatch):
    folder, edl, seg = show
    monkeypatch.setattr(relisten, "listen", lambda *a: [(0, 1, "Scroll down.")])
    seg["heard_ok"] = [600, 1200]
    assert relisten.check(edl, str(folder)) == []
    seg["in"] = 500
    assert len(relisten.check(edl, str(folder))) == 1


def test_a_recording_with_no_sound_file_is_skipped(show):
    folder, edl, _ = show
    (folder / "analysis/r1/audio16k.wav").unlink()
    assert relisten.check(edl, str(folder)) == []


def test_a_take_whisper_failed_on_is_heard_again_next_time(show, monkeypatch, capsys):
    folder, edl, _ = show
    monkeypatch.setattr(relisten, "listen", lambda *a: None)
    assert relisten.check(edl, str(folder)) == []
    assert "close" in capsys.readouterr().out
    monkeypatch.setattr(relisten, "listen", lambda *a: [(0, 1, "Scroll down.")])
    assert len(relisten.check(edl, str(folder))) == 1


def test_whisper_failing_isnt_the_same_as_silence(tmp_path, monkeypatch):
    class Done:
        returncode = 1
    monkeypatch.setattr(relisten.subprocess, "run", lambda *a, **k: Done())
    assert relisten.listen("x.wav", 0, 1) is None


def test_a_take_nobody_could_hear_is_named_for_review(show, monkeypatch):
    folder, edl, _ = show
    monkeypatch.setattr(relisten, "listen", lambda *a: None)
    relisten.check(edl, str(folder))
    assert relisten.unheard(edl, str(folder)) == ["close"]
    monkeypatch.setattr(relisten, "listen", lambda *a: [])
    relisten.check(edl, str(folder))
    assert relisten.unheard(edl, str(folder)) == []


@pytest.mark.parametrize("left", ["", '{"r1:600-1200": [[0, 1, "Scr'])
def test_a_half_written_memory_of_what_was_heard_is_started_again(show, monkeypatch, left):
    folder, edl, _ = show
    (folder / "check").mkdir()
    (folder / "check/heard.json").write_text(left)
    monkeypatch.setattr(relisten, "listen", lambda *a: [(0, 1, "Scroll down.")])
    assert len(relisten.check(edl, str(folder))) == 1
