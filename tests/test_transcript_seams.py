"""The transcript is made in chunks. A sentence that crosses a seam was written twice, which read as a stumble,
so the editor threw away a good take (the 10-23 package toss)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/infocus-show/scripts"))

import analyze  # noqa: E402


def test_words_said_once_across_a_seam_are_written_once():
    before = (121.64, 124.0, "trip to a mosque giving rise to")
    after = (122.7, 125.62, "mosque, giving rise to a federal lawsuit and a national")
    assert analyze.without_repeat(before, after) == (124.0, 125.62, "a federal lawsuit and a national")


def test_a_line_the_first_chunk_already_has_in_full_is_dropped():
    assert analyze.without_repeat((121.0, 124.0, "giving rise to"), (122.7, 124.1, "Rise to.")) is None


def test_a_real_stumble_after_the_line_ends_is_kept():
    after = (124.0, 126.0, "giving rise to a federal lawsuit")
    assert analyze.without_repeat((121.64, 124.0, "trip to a mosque giving rise to"), after) == after


def test_different_words_that_overlap_in_time_are_kept():
    after = (122.48, 124.6, "Pizza and snacks will be provided.")
    assert analyze.without_repeat((121.84, 122.84, "502."), after) == after


def test_transcribe_joins_its_chunks_without_repeating(tmp_path, monkeypatch):
    srts = iter(["1\n00:02:01,640 --> 00:02:04,000\ntrip to a mosque giving rise to\n",
                 "1\n00:00:02,700 --> 00:00:05,620\nmosque, giving rise to a federal lawsuit\n"])

    def run(cmd, **kw):
        if cmd[0] == "whisper-cli":
            (tmp_path / "chunk.srt").write_text(next(srts))

    monkeypatch.setattr(analyze.subprocess, "run", run)
    assert [w for _, _, w in analyze.transcribe("x.wav", str(tmp_path), 130)] == [
        "trip to a mosque giving rise to", "a federal lawsuit"]
