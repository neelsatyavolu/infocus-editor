"""The transcript is made in overlapping chunks. A sentence that crossed a seam was written twice, which read as a
stumble, so the editor threw away a good take (the 10-23 package toss); others lost words, which reads as a bad take."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / ".claude/skills/infocus-show/scripts"))

import analyze  # noqa: E402


def words(lines):
    return " ".join(w for _, _, w in lines)


def join(before, after):
    return analyze.join_chunks(before, after, 120.0, 4)


def test_words_said_once_across_a_seam_are_written_once():
    joined = join([(118.0, 121.6, "we went on a"), (121.64, 124.0, "trip to a mosque giving rise to")],
                  [(120.2, 122.6, "on a trip to a"), (122.7, 125.62, "mosque, giving rise to a federal lawsuit")])
    assert words(joined) == "we went on a trip to a mosque giving rise to a federal lawsuit"
    assert all(a < b for a, b, _ in joined) and all(p[1] <= n[0] for p, n in zip(joined, joined[1:]))


def test_words_in_a_line_each_chunk_starts_on_its_own_side_are_kept():
    # The first chunk's line starts after the middle of the overlap and the second's starts before it.
    joined = join([(118.0, 121.9, "That is it for today's show."), (122.1, 124.0, "Follow us on social media")],
                  [(121.5, 124.4, "Follow us on social media"), (124.4, 126.0, "at InFocusNews to")])
    assert words(joined) == "That is it for today's show. Follow us on social media at InFocusNews to"


def test_a_word_cut_off_by_the_end_of_the_chunk_is_taken_from_the_next_one():
    joined = join([(121.0, 124.0, "giving rise to a fed")], [(121.1, 125.6, "giving rise to a federal lawsuit")])
    assert words(joined) == "giving rise to a federal lawsuit"


def test_a_word_cut_off_by_the_start_of_the_chunk_is_taken_from_the_last_one():
    joined = join([(119.5, 123.8, "a trip to the mosque today")], [(120.0, 125.0, "ip to the mosque today and then")])
    assert words(joined) == "a trip to the mosque today and then"


def test_a_real_stumble_inside_the_overlap_is_kept():
    joined = join([(120.2, 121.8, "giving rise to"), (121.9, 124.0, "giving rise to a")],
                  [(120.2, 121.8, "giving rise to"), (121.9, 125.0, "giving rise to a federal lawsuit")])
    assert words(joined) == "giving rise to giving rise to a federal lawsuit"


def test_a_real_stumble_after_the_overlap_is_kept():
    joined = join([(121.6, 124.0, "to a mosque giving rise to")],
                  [(121.6, 124.0, "to a mosque giving rise to"), (124.1, 126.0, "giving rise to a federal lawsuit")])
    assert words(joined) == "to a mosque giving rise to giving rise to a federal lawsuit"


def test_different_words_that_overlap_in_time_are_kept():
    joined = join([(121.84, 122.84, "502.")], [(122.48, 124.6, "Pizza and snacks will be provided.")])
    assert words(joined) == "502. Pizza and snacks will be provided."


def test_a_silent_side_changes_nothing():
    line = (110.0, 112.0, "Good morning.")
    assert join([line], []) == [line]
    assert join([], [(130.0, 131.0, "Hello.")]) == [(130.0, 131.0, "Hello.")]


def test_transcribe_joins_its_chunks(tmp_path, monkeypatch):
    srts = iter(["1\n00:02:02,100 --> 00:02:04,000\nFollow us on social media\n",
                 "1\n00:00:01,500 --> 00:00:04,400\nFollow us on social media\n\n"
                 "2\n00:00:04,400 --> 00:00:06,000\nat InFocusNews to\n"])

    def run(cmd, **kw):
        if cmd[0] == "whisper-cli":
            (tmp_path / "chunk.srt").write_text(next(srts))

    monkeypatch.setattr(analyze.subprocess, "run", run)
    assert words(analyze.transcribe("x.wav", str(tmp_path), 130)) == "Follow us on social media at InFocusNews to"


def test_a_line_that_runs_past_the_overlap_is_kept_when_the_chunks_disagree():
    joined = join([(118.4, 124.0, "what it was. Wait I think I do")],
                  [(120.0, 133.2, "Thank you both, that does it for today's show.")])
    assert words(joined).endswith("Thank you both, that does it for today's show.")


def ordered(lines):
    return all(a < b for a, b, _ in lines) and all(p[0] <= n[0] for p, n in zip(lines, lines[1:]))


def test_new_words_never_get_an_empty_moment():
    joined = join([(121.0, 124.0, "Welcome to our show")], [(122.7, 123.8, "our show today")])
    assert words(joined) == "Welcome to our show today" and ordered(joined)


def test_a_short_line_both_chunks_heard_is_kept_once():
    assert words(join([(121.8, 123.95, "No.")], [(121.9, 124.1, "No.")])) == "No."


def test_a_line_only_the_earlier_chunk_heard_is_kept():
    joined = join([(120.5, 121.3, "Welcome back"), (121.4, 121.9, "Remember Friday.")],
                  [(120.5, 121.3, "Welcome back"), (124.5, 125.5, "Next story.")])
    assert words(joined) == "Welcome back Remember Friday. Next story."


def test_lines_stay_in_order_when_the_chunks_time_a_word_differently():
    joined = join([(122.9, 124.0, "today")], [(121.5, 122.0, "today"), (122.0, 123.0, "tomorrow")])
    assert words(joined) == "today tomorrow" and ordered(joined)
