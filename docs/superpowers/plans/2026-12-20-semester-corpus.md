# Semester Corpus and Answer Keys Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Collect every show the editor worked on this semester into a local corpus, with an answer key per aired show,
and count what producers asked to fix, so the bench (next plan) can score runs on every show.

**Architecture:** A new `bench/` package with a `python -m bench` CLI. It reads the Portal's Postgres read-only, pulls
files from the NAS over SSH with rsync (read-only), and writes everything under `~/InFocusEditor/corpus/`. Answer keys
come from the final version's `edl.json` when the editor's own cut aired, and from audio alignment of the aired file
against the recordings when a producer hand-edited the show.

**Tech Stack:** Python 3.12, uv, pytest, numpy, psycopg 3 (`psycopg[binary]`, new dev dependency), ffmpeg, rsync and
ssh, pillow. Reuses `editor/sync.py` (`read_audio`, `envelope`, `correlate_envelopes`).

**Spec:** `docs/superpowers/specs/2026-12-20-winter-break-improvement-design.md` (Phase 1, steps 1–4; "Answer keys
that are the editor's own cut"; "Holding out shows"; the dev set under "Run budget").

This is plan 1 of 3. Plan 2 (bench, Portal test flag, baseline on M04, Mac speed work, Linux spike) and plan 3
(improvement rounds) are written after this plan's summary exists, because their content depends on what it finds.

## Global Constraints

- The Portal database is opened **read-only**: libpq option `-c default_transaction_read_only=on` and
  `conn.read_only = True`, using the non-pooled `DIRECT_URL`. Nothing in `bench/` issues INSERT, UPDATE or DELETE.
- The DSN comes from the environment variable `PORTAL_DATABASE_URL` and is never printed, logged or written to a file.
- The NAS is only read: `rsync` pulls from `neel@ssh.infocuspaly.com:/volume2/InFocus Drive/<drive path>`; ssh goes
  through `~/Documents/GitHub/infocus-drive/scripts/nas-ssh.sh` with `SSHPASS` exported from 1Password
  (`op --account E3OXZANXQRDOBNXQMPXZ6YBHTY read 'op://Personal/6mozzuiudssaqsc7wp6wg6sxta/password'`). Never `sshpass`.
- The corpus lives outside the repo: `~/InFocusEditor/corpus/` (override with `INFOCUS_CORPUS`). No footage, names or
  producer messages are committed or sent to any outside service.
- The semester is show dates `2026-08-01` to `2026-12-31` (CLI flags `--from` / `--to`).
- No agent runs in this plan: it spends no AI plan usage.
- Files stay small (under 400 lines), functions typed, frozen dataclasses for records.

## Review Focus

1. **A show date with several jobs** (a Redo makes a new job): the answer key must come from the job whose output was
   published, not the newest job. Test in Task 1.
2. **A show that never aired** (no `ShowPublication`, or no `videoId`): it is listed in the inventory with
   `aired = no` and gets no answer key, without errors. Test in Task 1 and Task 4.
3. **Drive paths with spaces, parentheses and apostrophes** (`InFocus Show 10-21-2026 (1).mov`): rsync must pull them
   exactly. Test in Task 2 (argument building with `--protect-args`).
4. **Aired stretches that match no recording** (intro, outro, packages, a slate a producer added): they become `file` or
   `unknown` segments, not a crash, and the show's alignment confidence reflects them. Test in Task 5.
5. **Running out of disk** while pulling a semester of footage: `collect` refuses to start a show that would leave less
   than 50 GB free. Test in Task 2.

---

### Task 1: Read-only Portal reader and inventory

**Files:**
- Create: `bench/__init__.py`, `bench/__main__.py`, `bench/paths.py`, `bench/portal_db.py`, `bench/inventory.py`
- Modify: `pyproject.toml` (dev group: `"psycopg[binary]"`; `[tool.hatch.build.targets.wheel]` stays `["editor"]`;
  new pytest marker `portal: reads the live Portal database (needs PORTAL_DATABASE_URL)`)
- Test: `tests/bench/__init__.py`, `tests/bench/test_inventory.py`, `tests/bench/test_portal_db.py`

**Interfaces:**
- Produces:
  - `bench.paths.corpus_root() -> Path` (`INFOCUS_CORPUS` or `~/InFocusEditor/corpus`); `show_dir(date: str) -> Path`.
  - `bench.portal_db.connect(dsn: str, connect=psycopg.connect) -> psycopg.Connection`
  - `bench.portal_db.fetch_jobs(conn, start: str, end: str) -> list[dict]` (columns of `"ShowEditJob"`, ordered by
    `"showDate", "createdAt"`), `fetch_publications(conn, start, end) -> list[dict]` (`"ShowPublication"`),
    `fetch_manual_dates(conn, start, end) -> set[str]` (`"ShowManualEdit"."showDate"`),
    `fetch_house_rules(conn) -> str | None` (`"ShowEditorSettings"."houseRules"`).
  - `bench.inventory.ShowRecord` (frozen): `date, jobs: tuple[dict, ...], aired_job_id: str | None,
    publication: dict | None, hand_edited: bool, recording_paths: tuple[str, ...]`.
  - `bench.inventory.build_records(jobs, publications, manual_dates) -> list[ShowRecord]`
  - `bench.inventory.InventoryRow` (frozen) and `to_rows(records) -> list[InventoryRow]`; columns:
    `date, jobs, versions, fix_rounds, status, aired (yes/no), video_id, aired_from (editor vN | hand edit | none),
    hand_edited, cost_usd, run_minutes, error`.
  - `bench.inventory.write_csv(rows, path: Path) -> None`
  - CLI: `uv run python -m bench inventory [--from D] [--to D]` writes `<corpus>/inventory.csv` and
    `<corpus>/records.json` (the `ShowRecord`s, for later tasks; `conversation` and `checks` included) and
    `<corpus>/house_rules.txt` (today's house rules; older text isn't kept by the Portal).

- [ ] **Step 1: Write the failing tests** in `tests/bench/test_inventory.py`, using plain dict rows:
  - `test_aired_job_is_the_published_one`: two jobs for `2026-11-18`, the older one's `outputNasPath` equals the
    publication's `nasPath` → `aired_job_id` is the older job's id and `aired_from == "editor v<its version>"`.
  - `test_hand_edit_when_marked_manual`: date in `manual_dates` → `hand_edited is True`, `aired_from == "hand edit"`.
  - `test_hand_edit_when_published_file_is_not_an_editor_output`: publication `nasPath` matches no job's
    `outputNasPath` → `aired_from == "hand edit"`.
  - `test_not_aired`: no publication, or a publication with `videoId` None → row `aired == "no"`, `aired_from == "none"`.
  - `test_fix_rounds_count_producer_messages`: `conversation` with 3 `from: "producer"` and 2 `from: "editor"` entries
    → `fix_rounds == 3`.
  - `test_run_minutes`: `claimedAt` 10:00, `finishedAt` 10:12:30 → `run_minutes == 12.5`; missing either → empty.
  - `test_recording_paths_union_in_order`: two jobs with `sourcePaths` `["a.mov"]` and `["a.mov", "b.mov"]` →
    `("a.mov", "b.mov")`.
- [ ] **Step 2: Write `tests/bench/test_portal_db.py`:**
  - `test_connect_forces_read_only`: pass a fake `connect` that records its kwargs → `options` contains
    `-c default_transaction_read_only=on`, `row_factory` is `dict_row`, and the returned connection had
    `read_only = True` set.
  - `test_live_portal_rejects_writes` (`@pytest.mark.portal`, skipped without `PORTAL_DATABASE_URL`): `connect`, then
    `conn.execute('CREATE TEMP TABLE bench_probe (x int)')` raises `psycopg.errors.ReadOnlySqlTransaction`.
  - `test_live_portal_counts_jobs` (`portal`): `fetch_jobs(conn, "2026-08-01", "2026-12-31")` returns a non-empty list
    whose dicts have `showDate`, `conversation`, `checks`, `outputNasPath`.
- [ ] **Step 3: Run** `uv run pytest tests/bench -v` → FAIL (module `bench` not found).
- [ ] **Step 4: Implement** `paths.py`, `portal_db.py`, `inventory.py`, and `__main__.py` (argparse subcommands;
  this task adds `inventory`). Quote Prisma's camelCase identifiers (`"ShowEditJob"`, `"showDate"`). Dates compare as
  strings (`"showDate" BETWEEN %s AND %s`). `costUsd` and run times come straight from the job rows.
- [ ] **Step 5: Run** `uv run pytest tests/bench -v` → PASS (portal tests skipped), and the whole suite
  `uv run pytest` → no new failures.
- [ ] **Step 6: Run the live checks:**
  `PORTAL_DATABASE_URL="$(grep '^DIRECT_URL=' ~/Documents/GitHub/infocus-packages/.env | cut -d= -f2- | tr -d '"')" uv run pytest -m portal tests/bench -v`
  → both PASS. Then `… uv run python -m bench inventory` → prints the number of show dates and writes the CSV.
  Open it and confirm the 12-11 show reads `hand edit` (it was finished in Resolve).
- [ ] **Step 7: Commit** `feat(bench): read-only Portal inventory of the semester's shows`.

### Task 2: Pull a show's files from the NAS

**Files:**
- Create: `bench/nas.py`, `bench/collect.py`
- Test: `tests/bench/test_nas.py`, `tests/bench/test_collect.py`

**Interfaces:**
- Consumes: `ShowRecord`, `show_dir` (Task 1).
- Produces:
  - `bench.nas.NAS_HOST = "neel@ssh.infocuspaly.com"`, `NAS_ROOT = "/volume2/InFocus Drive"`,
    `NAS_SSH = Path("~/Documents/GitHub/infocus-drive/scripts/nas-ssh.sh").expanduser()`.
  - `bench.nas.rsync_args(drive_path: str, dest: Path) -> list[str]`: `rsync -a --partial --protect-args
    -e <NAS_SSH> <host>:<NAS_ROOT>/<drive_path> <dest>`.
  - `bench.nas.remote_sizes(drive_paths: list[str], run=subprocess.run) -> dict[str, int]` (one ssh call,
    `stat -c '%s\t%n'`; a missing file is absent from the result).
  - `bench.nas.pull(drive_path: str, dest: Path, run=subprocess.run) -> Path`; retries 3 times (password SSH through
    Access fails now and then), raises `NasError` after that.
  - `bench.collect.Transfer` (frozen): `drive_path: str, dest: Path`.
  - `bench.collect.plan_show(record: ShowRecord, root: Path) -> list[Transfer]`: each recording →
    `<show>/recordings/<name>`; the published file → `<show>/aired<ext>`; every bundle in each job's
    `checks.debugLogs[].path` → `<show>/debug/<file name>`.
  - `bench.collect.collect_show(record, root, pull=nas.pull, sizes=nas.remote_sizes, free=shutil.disk_usage) -> None`:
    also writes `<show>/show.json` (the record without the media) and `<show>/conversation.json` (all jobs'
    conversations, each entry tagged with its job id).
  - When the published `nasPath` is gone from the NAS, `collect_show` falls back to
    `yt-dlp -o '<show>/aired.%(ext)s' https://youtu.be/<videoId>` (the scheduled YouTube video is the truth of what
    aired) and records `"aired_source": "youtube"` in `show.json`.
  - CLI: `uv run python -m bench collect [--date D ...]` (default: every aired date in `records.json`).

- [ ] **Step 1: Write the failing tests:**
  - `test_rsync_args_protect_spaces_and_quotes`: drive path `Shows/InFocus Show 10-21-2026 (1).mov` and one with an
    apostrophe → args contain `--protect-args` and the remote argument is exactly
    `neel@ssh.infocuspaly.com:/volume2/InFocus Drive/Shows/InFocus Show 10-21-2026 (1).mov` (one list item, unquoted).
  - `test_pull_retries_then_raises`: fake `run` fails 3 times → `NasError`; fails twice then succeeds → returns dest.
  - `test_plan_show_targets`: a record with 2 recordings, a publication and 2 debug logs → 5 transfers with the dests
    above.
  - `test_collect_skips_files_already_complete`: a dest that exists with the remote size → `pull` not called for it.
  - `test_collect_refuses_when_disk_would_drop_below_50gb`: `free` reports 60 GB, remaining transfers total 20 GB →
    raises `CollectError` mentioning the show date, before any pull.
  - `test_collect_writes_show_and_conversation_json`: conversation entries carry `job` ids.
  - `test_collect_falls_back_to_youtube`: `remote_sizes` lacks the published path → the fake `run` gets a `yt-dlp`
    call with the `videoId` URL, and `show.json` has `aired_source == "youtube"`.
- [ ] **Step 2: Run** `uv run pytest tests/bench/test_nas.py tests/bench/test_collect.py -v` → FAIL.
- [ ] **Step 3: Implement** `nas.py` and `collect.py`; add the `collect` subcommand.
- [ ] **Step 4: Run** the tests → PASS.
- [ ] **Step 5: Live pull of one show:** export `SSHPASS` (Global Constraints), then
  `uv run python -m bench collect --date 2026-12-04` → the show folder has recordings, `aired.*`, at least one
  `debug/*.tar.gz`, `show.json`, `conversation.json`. Then run it for every date and report the corpus size.
- [ ] **Step 6: Commit** `feat(bench): pull each show's recordings, aired file and debug bundles from the NAS`.

### Task 3: Producer feedback, labelled and counted

**Files:**
- Create: `bench/feedback.py`
- Test: `tests/bench/test_feedback.py`

**Interfaces:**
- Consumes: `records.json` (Task 1).
- Produces:
  - `bench.feedback.KINDS = ("cut placement", "take choice", "card wording or facts", "name bar", "old graphic showing",
    "audio", "green screen or seating", "intro or outro", "timing or length", "failed or stuck run", "other")`.
  - `bench.feedback.Item` (frozen): `id: str` (`<date>/<job>/<n>`), `date, job_id, version: int | None, source`
    (`fix request | redo note | hand edit | run error`), `text: str`.
  - `bench.feedback.extract(records) -> list[Item]`: every `from: "producer"` conversation entry, every job `note`,
    one `hand edit` item per hand-edited date (text: the date and any conversation hint), and every job `error`.
  - `bench.feedback.write_sheet(items, path) -> None` writes `<corpus>/feedback.csv` with columns
    `id, date, source, text, kinds` (`kinds` empty); an existing sheet keeps its filled `kinds` for ids it already had.
  - `bench.feedback.count(path) -> dict[str, int]`; raises `FeedbackError` naming any id whose `kinds` is empty or
    holds a value not in `KINDS` (several kinds are separated by `;`).
  - CLI: `python -m bench feedback` (write or refresh the sheet), `python -m bench feedback --count` (print counts,
    most frequent first, with example ids).

- [ ] **Step 1: Write the failing tests:** extraction from each source; editor messages excluded;
  `test_refresh_keeps_labels`; `test_count_rejects_unknown_kind`; `test_count_splits_semicolons`
  (`"name bar;audio"` counts once in each).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Label the sheet (do this after Task 6).** Read every item and fill `kinds` by hand in `feedback.csv`. For a hand-edit item,
  use the debug bundle's `result.json` decisions and the gap between the editor's last version and the aired file
  (seen after Task 6) to name the kind. Then run `--count` and keep the output for the summary (Task 7).
- [ ] **Step 6: Commit** `feat(bench): extract and count producer feedback` (code only; the sheet stays in the corpus).

### Task 4: Answer keys from the editor's own aired cut

**Files:**
- Create: `bench/keys.py`
- Test: `tests/bench/test_keys.py`

**Interfaces:**
- Consumes: `ShowRecord`, the show folder from Task 2.
- Produces:
  - `bench.keys.bundle_for_version(show: Path, job_id: str, version: int) -> Path | None`: the newest
    `debug/<job>-v<version>-*.tar.gz`.
  - `bench.keys.read_bundle(tar: Path) -> dict[str, Any]`: `edl` (`show/edl.json`), `brief` (`brief.json`),
    `recordings` (`show/recordings.json`), `result` (`result.json`).
  - `bench.keys.editor_key(bundle: dict, record: ShowRecord) -> dict`: the bundle's `edl` plus
    `intro_end` = smallest `in` of the `source` segments, `outro_start` = largest `out`, and
    `"origin": "editor v<N>"`, `"cut_tolerance_frames": 60` (1 s at 59.94: the spec's looser tolerance).
  - `bench.keys.write_key(show: Path, key: dict, claim: dict) -> None` writes `golden/expected.json` and
    `golden/claim.json` (claim = `{"kind": "edit", "job": {...}, "brief": <bundle brief>, "downloads": []}`, the
    10-21 fixture's shape).
  - `bench.keys.duration_check(key: dict, aired: Path, probe=ffprobe_seconds) -> float`: the edit list's total length
    minus the aired file's, in seconds.
  - CLI: `python -m bench keys` builds editor keys for every show whose `aired_from` starts with `editor`, and lists
    the hand edits left for Task 6.

- [ ] **Step 1: Write the failing tests** with a tar built in `tmp_path`:
  - `test_editor_key_bounds_and_origin`: source segments `in` 1158/1890 and `out` 1890/8242 → `intro_end == 1158`,
    `outro_start == 8242`, `origin == "editor v3"`, `cut_tolerance_frames == 60`.
  - `test_bundle_for_version_picks_newest_stamp`.
  - `test_missing_bundle_returns_none` (a show whose bundle never uploaded is reported, not raised).
  - `test_write_key_matches_fixture_shape`: the written claim has the keys `kind, job, brief, downloads`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Live:** `uv run python -m bench keys`. Any show whose `duration_check` is off by more than 1 s is
  moved to the hand-edit list (the aired file isn't that version) and noted in the output.
- [ ] **Step 6: Commit** `feat(bench): answer keys from the editor's own aired cut`.

### Task 5: Aligning an aired file to its recordings by audio

**Files:**
- Create: `bench/align.py`
- Test: `tests/bench/test_align.py`

**Interfaces:**
- Consumes: `editor.sync.read_audio(path, seconds=…)`, `envelope`, `correlate_envelopes`, `ENV_RATE`, `MIN_CONFIDENCE`.
- Produces:
  - `bench.align.Span` (frozen): `aired_start_s, aired_end_s, source: str` (file name, or a package file name, or
    `"unknown"`), `source_start_s, confidence: float`.
  - `bench.align.align(aired: np.ndarray, sources: dict[str, np.ndarray], rate: int = ENV_RATE) -> list[Span]`
    (envelopes in, spans covering the whole aired timeline in order, out).
  - `bench.align.envelope_of(path: Path) -> np.ndarray` (whole file: `read_audio(path, seconds=10_800)`).

The algorithm (the tests don't determine it):
1. Slide a 3 s window over the aired envelope with a 0.5 s hop. For each window, first try the previous window's
   source and offset (correlation of the window against that source's matching stretch ≥ 0.8 normalized); otherwise
   correlate against every source with `correlate_envelopes` and keep the best whose confidence ≥ `MIN_CONFIDENCE`.
   A window with no match is `unknown`.
2. Merge consecutive windows with the same source whose offsets agree within 40 ms into one span.
3. Refine each boundary between two spans to 100 ms: walk outward in 100 ms blocks from the span's last confident
   window; the boundary is the first block whose normalized correlation with the source at the span's offset falls
   below 0.5.
4. Drop spans shorter than 0.5 s into their neighbours; the span's `confidence` is the median of its windows.

- [ ] **Step 1: Write the failing tests** with synthetic envelopes (seeded random noise passed through `envelope`):
  - `test_two_cuts_recovered`: aired = source A 10–40 s, then A 70–100 s → two spans, `source_start_s` 10.0 and 70.0
    within 0.1 s, aired boundary at 30.0 within 0.1 s.
  - `test_package_and_unknown`: aired = package P (0–8 s), A 20–50 s, then 5 s of unrelated noise → spans
    `P`, `A`, `unknown` in order.
  - `test_level_change_still_matches`: the aired copy is A scaled by 0.3 with light noise added → still one span.
  - `test_short_blip_merged`: a 0.3 s insert inside an A span doesn't split it.
- [ ] **Step 2: Write the fixture test** `test_aligns_10_21_preview` (`@pytest.mark.fixtures`, skipped when missing):
  align `fixtures/2026-10-21/InFocus Show 10-21-2026 Edit/InFocus Show 10-21-2026 (preview).mp4` against
  `InFocus Show 10-21-2026.mov` plus the edl's package files; every `source` segment of that folder's `edl.json` has
  a span whose source in/out converted to frames (60000/1001) is within 6 frames.
- [ ] **Step 3: Run** `uv run pytest tests/bench/test_align.py -v` → FAIL.
- [ ] **Step 4: Implement** `align.py`.
- [ ] **Step 5: Run** the unit tests → PASS; then `uv run pytest -m fixtures tests/bench/test_align.py -v` → PASS.
  If 6 frames isn't reached, tighten step 3 to 20 ms blocks before changing the test.
- [ ] **Step 6: Commit** `feat(bench): align an aired show to its recordings by audio`.

### Task 6: Answer keys for hand-edited shows

**Files:**
- Create: `bench/campick.py`, `bench/handkey.py`
- Modify: `bench/__main__.py` (`keys` also builds hand-edit keys)
- Test: `tests/bench/test_campick.py`, `tests/bench/test_handkey.py`

**Interfaces:**
- Consumes: `align`, `Span`, `envelope_of` (Task 5); `read_bundle`, `write_key` (Task 4).
- Produces:
  - `bench.campick.frame_gray(path: Path, t: float, size=(160, 90)) -> np.ndarray` (ffmpeg, one frame).
  - `bench.campick.pick(aired: np.ndarray, candidates: dict[str, np.ndarray]) -> tuple[str, float]`: the camera whose
    frame has the highest normalized cross-correlation with the aired frame; pixels that are green in the candidate
    (HSV hue 35–85°, saturation > 0.35; computed by the caller from the colour frame) are masked out of both.
    Returns the camera and its margin over the runner-up.
  - `bench.handkey.hand_key(spans: list[Span], recordings: dict, fps: str, cams: dict[str, str]) -> dict`:
    `segments` in aired order (`source` spans → `{"kind": "source", "cam", "in", "out", "confidence"}` in frames;
    package spans → `{"kind": "file", "path"}`; `unknown` → `{"kind": "unknown", "seconds"}`), `intro_end`,
    `outro_start`, `"origin": "hand edit"`, `"cut_tolerance_frames": 15`, `"min_confidence"`. No cards and no overlay
    count: the bench scores cards against the brief and covers by `coversClean`, so a hand key doesn't need them.
  - For multi-camera shows (`recordings.json` lists M/L/R files that share audio), align against the reference file
    only, then call `pick` at 3 points inside each span; the majority camera is the span's `cam`.

- [ ] **Step 1: Write the failing tests:**
  - `test_pick_prefers_matching_camera`: three synthetic frames, the aired frame is camera L plus noise → `"L"`.
  - `test_pick_ignores_green_backdrop`: candidates that differ only in green pixels and the person's position → picks
    by the person.
  - `test_hand_key_frames_and_kinds`: spans → segment kinds, frames at 60000/1001, `origin == "hand edit"`,
    `cut_tolerance_frames == 15`, `unknown` kept with its length.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Live:** `uv run python -m bench keys` now writes keys for the hand edits too; the output lists each
  show's `min_confidence` and seconds of `unknown`.
- [ ] **Step 6: Commit** `feat(bench): answer keys for hand-edited shows from audio alignment`.

### Task 7: Spot-check sheets, held-out split and the summary

**Files:**
- Create: `bench/review.py`, `bench/split.py`, `bench/summary.py`
- Test: `tests/bench/test_split.py`, `tests/bench/test_summary.py`

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `bench.review.sheet(show: Path, key: dict, out: Path) -> Path`: one JPEG per show, a row per cut: the aired
    frame 0.5 s each side of the cut next to the frame the key says it came from (pillow, 320 px wide frames).
  - `bench.split.show_facts(corpus: Path) -> list[dict]`: per aired show with a key,
    `{"date", "kind" (program | iso | green, from the newest bundle's recordings.json), "feedback": <labelled item count>}`.
  - `bench.split.split(shows: list[dict], seed: int = 20261220) -> dict[str, list[str]]` → `{"held_out", "dev",
    "rest"}`: held out is a quarter (rounded up) of aired shows; dev is 6 of the rest. Every recording kind present
    (`program`, `iso`, `green`, from `recordings.json`) appears in both held out and dev when at least 2 shows have it.
    Dev prefers shows with the most labelled feedback. Written to `<corpus>/split.json`; once it exists, `split`
    refuses to change it without `--force`.
  - `bench.summary.write(corpus: Path) -> Path` → `<corpus>/SUMMARY.md`: show count and kinds, aired vs hand edit,
    fix rounds per show, the feedback counts, run time and cost spread, keys built and their confidence, the shows
    queued for a by-eye check, and the split. Held-out shows appear only by date and kind.
  - CLI: `python -m bench review`, `python -m bench split`, `python -m bench summary`.

- [ ] **Step 1: Write the failing tests:** `test_split_quarter_held_out`, `test_split_covers_each_kind`,
  `test_split_is_stable_and_guarded`, `test_summary_hides_held_out_scores` (no key confidence or feedback text for
  held-out dates in the text).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: By-eye check.** Make sheets for every hand key whose `min_confidence` < 3 or with over 10 s
  `unknown`, plus 3 non-held-out keys picked at random. Look at each. Fix the key (or mark it `"trusted": false`) for
  any cut that's more than 15 frames off.
- [ ] **Step 6: Run** `uv run python -m bench summary` and the whole test suite `uv run pytest` → no failures.
- [ ] **Step 7: Commit** `feat(bench): spot-check sheets, held-out split and corpus summary`, then show the user
  `SUMMARY.md`'s numbers. Plan 2 is written from them.
