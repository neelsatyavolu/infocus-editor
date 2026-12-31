from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path

import pytest

from bench import timings

LOG = """\
2026-12-03 21:03:13.590 INFO    editor.progress: progress: download: Downloading the recording
2026-12-03 21:03:20.000 DEBUG   editor.sessions: something else
2026-12-03 21:06:34.146 INFO    editor.progress: progress: analyze: Checking the feeds
2026-12-03 21:07:34.146 INFO    editor.progress: progress: analyze: Still checking
2026-12-03 21:09:39.545 INFO    editor.progress: progress: graphics: Rendering graphics
2026-12-03 21:21:31.402 INFO    editor.progress: progress: render: Rendering the episode
2026-12-03 21:22:41.714 INFO    editor.progress: progress: check: Checking the episode
2026-12-03 21:31:01.097 INFO    editor.worker: done
"""


def test_stages_merge_repeats_and_run_to_the_last_line():
    got = timings.stages(LOG)
    assert [s.name for s in got] == ["download", "analyze", "graphics", "render", "check"]
    assert got[0].seconds == pytest.approx(200.556)
    assert got[1].seconds == pytest.approx(185.399)
    assert got[-1].seconds == pytest.approx(499.383)  # until the log's last timestamp


def test_repeated_stage_later_adds_up():
    log = LOG.replace("check: Checking the episode", "render: Rendering again")
    got = timings.stages(log)
    assert [s.name for s in got] == ["download", "analyze", "graphics", "render"]
    assert got[-1].seconds == pytest.approx(70.312 + 499.383, abs=0.01)


def test_turn_usage_sums_and_skips_bad_lines():
    lines = [json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4,
                                                             "output_tokens": 2}}),
             "not json",
             json.dumps({"type": "item.completed", "item": {}}),
             json.dumps({"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 1}})]
    assert timings.turn_usage("\n".join(lines)) == {"agent_turns": 2, "input_tokens": 15,
                                                    "cached_input_tokens": 4, "output_tokens": 3}


def _add(t: tarfile.TarFile, name: str, text: str) -> None:
    data = text.encode()
    info = tarfile.TarInfo(name)
    info.size = len(data)
    t.addfile(info, io.BytesIO(data))


def test_for_bundle(tmp_path: Path):
    tar = tmp_path / "job-v2-abc.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        _add(t, "logs/editor.log", LOG)
        _add(t, "brief.json", json.dumps({"kind": "fix", "version": 2}))
        _add(t, "logs/agent-01-codex.jsonl", json.dumps({"type": "turn.completed", "usage": {"input_tokens": 7}}))
    row = timings.for_bundle(tar)
    assert (row["version"], row["kind"], row["agent_turns"], row["input_tokens"]) == (2, "fix", 1, 7)
    assert row["analyze_s"] == pytest.approx(185.399)
    assert row["total_s"] == pytest.approx(1667.507)


def test_a_fix_bundle_counts_only_its_own_run(tmp_path: Path):
    log = LOG + ("2026-12-03 21:31:05.000 INFO    editor.progress: progress: upload: Uploading\n"
                 "2026-12-04 03:00:00.000 INFO    editor.progress: progress: fix: Applying the fix for v2\n"
                 "2026-12-04 03:02:00.000 INFO    editor.progress: progress: render: Rendering\n"
                 "2026-12-04 03:05:00.000 INFO    editor.progress: progress: upload: Uploading\n"
                 "2026-12-04 03:06:00.000 INFO    editor.worker: done\n")
    assert [s.name for s in timings.last_run(timings.stages(log))] == ["fix", "render", "upload"]
    tar = tmp_path / "job-v2-abc.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        _add(t, "logs/editor.log", log)
        _add(t, "brief.json", json.dumps({"kind": "fix", "version": 2}))
    row = timings.for_bundle(tar)
    assert row["total_s"] == pytest.approx(360.0)
    assert "download_s" not in row
