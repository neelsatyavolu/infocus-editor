# Improvement round 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the faults the semester feedback and the 2026-12-20 baseline point at (green-screen camera swaps,
cut points inside speech, off-centre side takes, a slow encoder fallback), prove them on the dev set against the
saved baseline, then choose between gpt-6.2-sol low and medium.

**Architecture:** Each fix is a script or editor change with a failing test first, using numbers from real corpus
runs, run without the agent (no plan usage). Only the round gate (Task 6) and the model comparison (Task 7) spend agent
runs. Releasing to the studio Mac (Task 8) is a stop-and-ask.

**Tech Stack:** Python 3 (uv, pytest), ffmpeg/ffprobe, the bench in `bench/`, the show scripts in
`.claude/skills/infocus-show/scripts/`.

**Spec:** `docs/superpowers/specs/2026-12-20-winter-break-improvement-design.md` (Phase 3). Baseline and findings:
`~/InFocusEditor/corpus/SUMMARY.md`, section "Baseline".

## Global Constraints

- Models: only gpt-6.2-sol low and medium. No other model or effort.
- Run budget: 110 agent runs over the break, never past 130 without asking. 14 used at the start of this plan.
- Nothing schedules, publishes or notifies. No writes to the Portal DB or Drive except Portal test jobs.
- No footage, student names or producer messages to any outside service, commit, or test fixture. Tests use numbers
  (frame counts, shares, margins) taken from the corpus, never names or text.
- Don't use the Windows PC INTELGAMER.
- Held-out shows (11-18, 11-20, 12-02): never read their scores or keys, never tune on them.
- Ship gate as in the spec: every dev show that aired at baseline still airs, no show drops more than 1.5 points,
  mean higher (or equal and faster or cheaper). A failing or dropping show gets one re-run.
- Conventional commits, no attribution lines. Don't push, merge or release without asking.

## Review Focus

1. **Three-camera green-screen swaps where only one file's evidence is strong.** Both files must swap, and a
   third file must never end up sharing a camera. Test in Task 1.
2. **Program-feed shows have no per-camera analysis.** The new cut-point rule must skip them cleanly, not crash or
   fail every cut. Test in Task 2.
3. **A cut inside speech that is a deliberate splice** (the skill allows splicing mid-retake at a sentence
   boundary). The rule must allow a pause of at least 0.12 s inside a speech run, not only gaps between runs. Test in
   Task 2.
4. **The hardware encoder short by frames on both tries.** It must still fall back to libx264, and a missing encoder
   must not cost a retry. Test in Task 4.
5. **Two-anchor side takes.** The centring change (Task 3) applies only to single-anchor side takes and must
   leave pairs exactly as they were. Test in Task 3.

---

### Task 1: Complete a camera swap when the Portal has two side cameras the wrong way round

12-09's producer fix said to swap L and R. The editor saw that Left.mov showed R, but the picture evidence for
Right.mov showing L was below the thresholds, so the single correction would have clashed, and it kept both
Portal roles (`editor/recordings.py:_check_portal_cameras`).

**Files:**
- Modify: `editor/recordings.py` (`_check_portal_cameras`)
- Test: `tests/test_recordings.py`

**Interfaces:**
- Consumes: `Profile.camera_ranking() -> list[tuple[str, float]]`, `Profile.share(cam) -> float`, the existing
  `CLEAR_MAJORITY = 0.6` and `CONTRADICTED = 0.05`.
- Produces: no new names; behaviour only.

- [ ] **Step 1: Measure 12-09.** Run the detector (no agent) on `~/InFocusEditor/corpus/2026-12-09/recordings/` with
  the claim's Portal roles from `bench/claim.json`, and print each file's `camera_ranking()`. Write the shares into
  the ledger (numbers only). Expected: Left.mov's top camera is R with share ≥ 0.6; Right.mov's top camera is L, below
  the thresholds.
- [ ] **Step 2: Write the failing test** `test_a_swap_completes_when_only_one_side_clearly_shows_the_other_camera`
  in the style of `test_portal_side_cameras_the_picture_clearly_contradicts_follow_the_picture`: M file `role="M"`;
  file A `role="L"`, picture `["R"] * 24 + ["M"]`; file B `role="R"`, picture using the shares measured in step 1
  (B's top camera L, but under `CLEAR_MAJORITY`). Assert roles A → R, B → L, `not found.needs_review`, and one
  unflagged `roles` decision per file saying "used it as".
- [ ] **Step 3: Write the guard test** `test_a_clash_that_is_not_a_swap_keeps_the_portal_roles`: A `role="L"`
  clearly shows R; B `role="R"` shows mostly M. Assert both keep their Portal roles and the "would clash" flag is
  still raised.
- [ ] **Step 4: Run both** with `uv run pytest tests/test_recordings.py -q -k "swap or clash"`. Expected: the first FAILS
  (B stays R), the second PASSES.
- [ ] **Step 5: Implement** in `_check_portal_cameras`: when the strong proposals clash, look for a pure swap.
  Proposal A: Portal X → camera Y. File B has Portal role Y, and B's top camera in `camera_ranking()` is X. Then add
  the proposal B: Y → X, whatever its share. Re-check for a clash, and only then apply. Anything else keeps today's
  behaviour.
- [ ] **Step 6: Run** `uv run pytest tests/test_recordings.py -q`. Expected: all pass.
- [ ] **Step 7: Commit** `fix(recordings): finish an L/R swap when one side's picture proves it`.

### Task 2: A verify rule that every cut lands outside speech

The 12-04 baseline run cut 0.3 s into a sentence (its in-point at 180.3 s, speech from 179.98 s). Nothing caught it.

**Files:**
- Modify: `.claude/skills/infocus-show/scripts/verify_render.py` (new `rule_cut_in_speech`, wired into the rules run in
  `main`)
- Test: `tests/test_verify_render.py`

**Interfaces:**
- Consumes: `source_segments(edl)`, `load_analysis(show_dir, edl, rid)` (its `speech_runs_s`: list of `[start, end]`
  seconds per recording), `fail(n, detail, **where)`.
- Produces: `rule_cut_in_speech(edl, show_dir) -> list[dict]`, the same failure shape as the other rules, with the
  next free rule number.

- [ ] **Step 1: Write the failing tests:**
  - `test_a_cut_inside_a_speech_run_fails`: one source segment whose `in` is 0.3 s after a speech run starts. Expect
    exactly one failure naming the segment id.
  - `test_a_cut_in_a_pause_passes`: the in-point is 0.2 s before a speech run starts. Expect no failure.
  - `test_a_splice_at_a_short_pause_inside_a_run_passes`: speech runs `[[10.0, 12.0], [12.15, 14.0]]`, cut at
    12.07 s. Expect no failure.
  - `test_recordings_without_speech_runs_are_skipped`: no `speech_runs_s`. Expect no failure and no crash.
  - Thresholds: a cut fails when it lies more than `CUT_SPEECH_TOL_S = 0.12` inside a run. Back-to-back segments
    on the same recording (out == next in) are one take and aren't checked at the join.
- [ ] **Step 2: Run** `uv run pytest tests/test_verify_render.py -q -k speech`. Expected: FAIL (rule missing).
- [ ] **Step 3: Implement** `rule_cut_in_speech`. Seconds = frame / the recording's fps. Check each take's in and out
  against that recording's runs.
- [ ] **Step 4: Run** the tests, then the rule alone against the 12-04 baseline job dir:
  `uv run python .claude/skills/infocus-show/scripts/verify_render.py <job>/show` (or the rule's entry point).
  Expected: one failure, at the take starting at frame 10807. Then run every other dev show's baseline job dir.
  Expected: no new failures. Record each result in the ledger. If a dev show fails, read the cut and decide whether
  the rule or the cut is wrong; ledger it as a Ruling.
- [ ] **Step 5: Add one line to `SKILL.md` under "Where to cut"** saying that verify now fails a cut inside speech, so
  the agent sees why.
- [ ] **Step 6: Commit** `feat(verify): fail a cut that lands inside speech`.

### Task 3: Centre single-anchor side takes

12-04's only fix request: camera two had more empty space on the right than the left.

**Files:**
- Modify: `.claude/skills/infocus-show/scripts/seat.py` (`fit` or `even_sides`, whichever owns a single anchor's
  horizontal placement)
- Test: `tests/test_recomposite_seat.py`

**Interfaces:**
- Consumes: the `fit(geom, boxes, touch, alphas, rest=None)` result (transforms with `tx`).
- Produces: `side_margins(alpha, transform, width) -> tuple[int, int]`, the empty columns left and right of the
  anchor's silhouette after the transform. It's used by the test and by the check in step 4.

- [ ] **Step 1: Measure.** Using the 12-04 baseline job's `show/Recomposite/plan.json` and its mattes, print
  `side_margins` for every side take. Expected: at least one single-anchor take with
  `|left − right| > 0.03 × width`. Ledger the numbers. If none is off-centre, the fault was the old release's: ledger
  a Ruling, skip steps 2–5, and commit only `side_margins` and its test.
- [ ] **Step 2: Write the failing test** `test_a_single_anchor_side_take_is_centred`: a synthetic alpha with the
  silhouette's margins from step 1. Assert `abs(left - right) <= 0.02 * width` after `fit`.
- [ ] **Step 3: Write the guard test** `test_pairs_are_placed_as_before`: a two-anchor take's transform is unchanged
  from today's output (capture today's value in the test).
- [ ] **Step 4: Implement** centring by silhouette extent (not face box) for single-anchor side takes, keeping the
  existing limits that stop a body from leaving the frame or the desk.
- [ ] **Step 5: Run** `uv run pytest tests/test_recomposite_seat.py tests/test_recomposite_verify.py -q`. Expected:
  all pass.
- [ ] **Step 6: Commit** `fix(seat): centre a lone anchor on a side camera by silhouette`.

### Task 4: Retry the hardware encoder before falling back

On the 12-09 baseline, a re-render on `h264_videotoolbox` wrote 17051 of 17060 frames, and the libx264 fallback took
about 10 minutes. The first render on the same show took 40 s on the hardware encoder.

**Files:**
- Modify: `.claude/skills/infocus-show/scripts/build_ffmpeg.py` (`encode`)
- Test: `tests/test_build_ffmpeg.py`

**Interfaces:**
- Consumes: `encoders()`, `video_frames(path)`.
- Produces: `VT_TRIES = 2`. `encode` keeps its signature and return value.

- [ ] **Step 1: Write the failing tests** (monkeypatch `subprocess.run`, `video_frames` and `encoders`, no real ffmpeg):
  - `test_a_short_hardware_encode_is_retried_once`: first VideoToolbox try is short, second exact. Expect
    `encode` returns `"h264_videotoolbox"` and libx264 never runs.
  - `test_two_short_hardware_encodes_fall_back_to_libx264`: expect `"libx264"`.
  - `test_no_hardware_encoder_goes_straight_to_libx264`: `encoders()` False. Expect one ffmpeg call.
- [ ] **Step 2: Run** `uv run pytest tests/test_build_ffmpeg.py -q -k "hardware or libx264"`. Expected: the first FAILS.
- [ ] **Step 3: Implement** by repeating the VideoToolbox codec entry `VT_TRIES` times in `video_codecs`, and logging
  each short try as today.
- [ ] **Step 4: Run** `uv run pytest tests/test_build_ffmpeg.py -q`. Expected: all pass.
- [ ] **Step 5: Commit** `perf(render): retry VideoToolbox once before the slow libx264 fallback`.

### Task 5: Measure where green-screen graphics and analysis time goes

On green-screen shows the graphics stage took 4–11 min and analysis took 3–10 min. Measure before changing anything.

**Files:**
- Create: `bench/profile_stages.py` (reads a job's `logs/editor.log` and the agent's tool calls, and prints the
  wall-clock per script call in the graphics and analyze stages)
- Test: `tests/bench/test_profile_stages.py`

**Interfaces:**
- Consumes: `bench.timings.stages(log_text)`.
- Produces: `script_calls(log_text) -> list[tuple[str, str, float]]` (stage, script name, seconds).

- [ ] **Step 1: Write the failing test** `test_script_calls_are_timed_from_tool_call_to_result` on a 6-line synthetic
  log (two `codex: tool Bash:` lines naming `recomposite.py` and `analyze.py`, each followed by a `result` line).
  Assert the two tuples and their seconds.
- [ ] **Step 2: Implement**, then run it on the 10-30, 12-04 and 12-09 baseline logs. Write the top five script
  calls per show by time into `~/InFocusEditor/corpus/SUMMARY.md` under "Baseline".
- [ ] **Step 3: Rule on one speed change** from those numbers, and ledger it as a Ruling with the expected saving.
  Candidates are parallel per-take recomposite, or analysing the camera files in parallel. Change nothing if no
  script call takes over 2 minutes. If there is a change, it gets its own TDD steps: a test that the parallel and
  serial outputs are identical on a small synthetic input.
- [ ] **Step 4: Commit** `feat(bench): time each script call in a run`, plus the change's own commit if any.

### Task 6: Round gate on the dev set

- [ ] **Step 1:** `uv run pytest -q` across the whole repo. Expected: all pass.
- [ ] **Step 2:** `uv run python -m bench run --set round1 --shows dev --setup sol-medium` (6 runs).
- [ ] **Step 3:** `uv run python -m bench report --set round1 --against`. Expected: the gate passes. If a show fails or
  drops, re-run only that show once (`--retry`, or delete its run dir and run `--shows <date>`) and report again.
- [ ] **Step 4:** Write the round's table and gate result into SUMMARY.md and the ledger. If the gate fails, find which
  task's change caused it (read the failing show's run) and revert only that change.

### Task 7: gpt-6.2-sol low against medium

- [ ] **Step 1:** `uv run python -m bench run --set model --shows dev --setup sol-low,sol-medium --repeat 2`. That's
  24 runs. To save 6, copy the round 1 medium run dirs in as `model/<show>-sol-medium-1` first, if no code changed
  since Task 6. `bench run` skips runs that already have a result, so this costs 18.
- [ ] **Step 2:** `bench report --set model`. Pick by airable rate, then mean quality (low must be within 1.5
  points), then minutes, then cost.
- [ ] **Step 3:** If low wins, change `MODEL`/`EFFORT` in `editor/backends/codex.py` with its test updated first, and
  commit `feat(codex): default to gpt-6.2-sol low`. Otherwise ledger the numbers and keep medium.

### Task 8: Release (stop and ask)

- [ ] **Step 1:** Ask the user before releasing. If they agree: `scripts/release.sh`, wait for M04 to update, then
  one Portal test job (the 12-09 recordings in `Shows/_test`) as in plan 2 Task 9, scored against the 12-09
  key the way plan 2 Task 9 did (bundle into `runs/testjob-<version>/`, then `bench report --set testjob-<version>`).
- [ ] **Step 2:** Confirm no publication changed and no notice went out, as before.

The final held-out check (about 3 runs) is its own short plan at the end of break.
