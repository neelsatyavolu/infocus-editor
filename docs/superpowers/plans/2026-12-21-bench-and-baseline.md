# Bench and Baseline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Measure today's editor on the whole semester: where the studio Mac's minutes went, and how today's release scores on every show with a brief. Build the safe Portal test-job path for later releases.

**Architecture:** This extends the `bench/` package from plan 1.
- `timings.py` reads the semester's debug bundles. That gives real studio-Mac stage times at no plan usage.
- `claims.py` rebuilds each show's first-edit claim from the corpus.
- `run.py` runs the real editor (`editor.runner.run_job` with the fake Portal and drive from `tests/test_golden.py`) on one show in its own process, with a run budget.
- `score.py` generalises the November rules to every show's answer key. `report.py` compares a run set against a saved baseline and applies the ship gate.
- The Portal test-job flag is a separate PR on `infocus-portal`.

**Tech Stack:** Python 3.12, uv, pytest, numpy; the editor's own runner and backends; Codex CLI (gpt-6.2-sol). Portal: Next.js, Prisma, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-20-winter-break-improvement-design.md` (Phase 2, Holding out shows, Answer keys that are the editor's own cut, Ship gate, Run budget). Plan 1, `docs/superpowers/plans/2026-12-20-semester-corpus.md`, is complete (PR #26).

## Global Constraints

- **Models:** only `gpt-6.2-sol` at efforts `low` and `medium`. No other model or backend runs.
- **Run budget:** about 110 agent runs for the whole break, and ask the user before going past 130. Every agent run is counted in `<corpus>/runs/ledger.csv`.
- **Read-only:** nothing writes to the Portal database or the NAS. The exceptions are Task 8's PR (merged and deployed only with the user's OK) and Task 9's test job inputs (only after that OK).
- **Never publish:** nothing schedules, publishes or notifies producers. A test job must not create or change a `ShowPublication` row, or touch a real job for the same date.
- **Held-out shows** (`split.json` `held_out`: 11-18, 11-20, 12-02): reports show only pass/fail and crash/timeout. No scores, keys or cut details are printed for them until the final check.
- **Cut tolerance:** keys with `origin` "editor vN" give full marks within 60 frames; hand keys within 15. Both reach zero at 180 frames.
- **Ship gate (dev set, 1 run per show):**
  - every dev show that aired at baseline still airs;
  - no show drops more than 1.5 quality points;
  - the mean is higher, or equal while faster or cheaper;
  - one re-run is allowed per failing show.
- **Nothing leaves the Mac:** no footage, student names or producer messages go to services other than the AI backends the editor already uses. The corpus stays outside the repo.
- **Secrets:** SSHPASS and PORTAL_DATABASE_URL come from 1Password or `.env` and are never printed.
- **Style:** small files, conventional commits, no attribution lines.

## Review Focus

1. **Recycle-bin rename suffixes.** Synology adds `.#1`, `.#2`, … to a folder whose name was already in the bin. A Drive path must still be found, without matching a different folder (`Cycle 1` against `Cycle 10`). Test in Task 1.
2. **A run that crashes, times out or is killed mid-way.** It's recorded as not airable and counted against the budget, and the next `bench run` skips it unless asked to retry. Test in Task 4.
3. **A show whose claim can't be rebuilt.** This covers no v1 bundle, a missing package or a recording not in the corpus. The show is skipped with a reason, never run with a partial claim. Test in Task 3.
4. **Held-out details leaking into a report.** This includes the comparison table and its error messages. Test in Task 6.
5. **Budget accounting across processes and machines.** Two `bench run` processes, or a re-run after a crash, must not double-count or lose a run. The ledger is append-only, one line per started run. Test in Task 4.

---

### Task 1: Find recycled files whose folders were renamed

**Files:**
- Modify: `bench/nas.py`
- Test: `tests/bench/test_nas.py`

**Interfaces:**
- Produces: `nas.renamed_match(drive_path: str, found: list[str]) -> str | None`, and `locate()` falls back to it for paths it can't find.

- [ ] **Step 1: Write the failing tests**

```python
def test_renamed_match_allows_recycle_suffix_on_folders():
    found = ["/volume2/InFocus Drive/#recycle/Package Storage/Cycle 2/Lodge.#1/Final Cut/Lodge.mp4",
             "/volume2/InFocus Drive/#recycle/Package Storage/Cycle 20/Lodge/Final Cut/Lodge.mp4"]
    assert nas.renamed_match("Package Storage/Cycle 2/Lodge/Final Cut/Lodge.mp4", found) == found[0]
    assert nas.renamed_match("Package Storage/Cycle 3/Lodge/Final Cut/Lodge.mp4", found) is None

def test_locate_falls_back_to_renamed_folders():
    # first ssh call (stat) finds nothing; second (find) lists a renamed copy; third (stat) sizes it
```

- [ ] **Step 2: Run them.** `uv run pytest tests/bench/test_nas.py -q`. Expected: FAIL (`renamed_match` missing).
- [ ] **Step 3: Implement.**
  - A component matches when it is equal to the wanted name, or is that name followed by `.#<digits>`. The file name itself must match exactly.
  - `locate` takes the paths still missing after its stat and runs one `find <RECYCLE>/<top folder> -name <basename>` per missing path, each argument through `shlex.quote`. It keeps the first `renamed_match`, then stats the matches in one call.
  - ssh exit 255 still raises `NasError`.
- [ ] **Step 4: Run the tests** (expected PASS). Then run `SSHPASS=… uv run python -m bench collect` and `uv run python -m bench keys`.
  - Expected: `missing:` lists only packages that are really gone.
  - Editor keys print `length off by ±x.xx s` with |x| ≤ 1, or are re-routed as hand edits.
- [ ] **Step 5: Commit** with `fix(bench): find recycled packages whose folders the bin renamed`.

### Task 2: Where the studio Mac's minutes went

**Files:**
- Create: `bench/timings.py`, `tests/bench/test_timings.py`
- Modify: `bench/__main__.py` (`timings` subcommand), `bench/summary.py` (a "Time per stage" section)

**Interfaces:**
- Produces:
  - `timings.stages(editor_log: str) -> list[Stage]`, where `Stage(name: str, start: datetime, seconds: float)`. Consecutive `editor.progress: progress: <stage>:` lines of the same name merge, and the last stage runs to the log's final timestamp.
  - `timings.turn_usage(agent_jsonl: str) -> dict[str, int]`: the summed `turn.completed.usage`.
  - `timings.for_bundle(tar: Path) -> dict`. Its keys are `version`, `kind`, per-stage seconds, `total_s`, `agent_turns`, `input_tokens`, `cached_input_tokens` and `output_tokens`.
  - CLI `bench timings` writes `<corpus>/timings.csv` with one row per bundle.

- [ ] **Step 1: Write the failing tests.** Feed a 6-line log with stages download, analyze, analyze, graphics, render, check (made-up times). Assert merged names, the seconds between starts and the last stage's end. `turn_usage` sums two `turn.completed` lines and ignores bad JSON.
- [ ] **Step 2: Run them.** Expected: FAIL (module missing).
- [ ] **Step 3: Implement.** Log timestamps look like `2026-12-03 21:03:13.590`. There is no timezone, so only differences are used.
- [ ] **Step 4: Run the tests** (expected PASS). Then `uv run python -m bench timings && uv run python -m bench summary`.
  - Expected: one row per bundle across 10 shows (about 19 bundles).
  - SUMMARY gets a table of the median and max minutes per stage, first edits and fixes apart.
  - Held-out shows are counted in the medians but not listed by name.
- [ ] **Step 5: Commit** with `feat(bench): stage times and token use from the semester's debug logs`.

### Task 3: First-edit claims from the corpus

**Files:**
- Create: `bench/claims.py`, `tests/bench/test_claims.py`
- Modify: `bench/__main__.py` (`claims` subcommand)

**Interfaces:**
- Consumes: `records.json` (the job row: `sourcePaths`, `note`, `recomposite`, `outputNasPath`); the v1 bundle's `brief.json` (anchors, announcements, submissions, pastCards, roster, packages, filmedOn); `collect.package_downloads(editor_log)`, which maps package Drive paths to local names; `portal_db.fetch_house_rules`, via the `houseRules` saved in `<corpus>/house_rules.md` by `inventory`.
- Produces:
  - `claims.first_edit(show: Path, record: ShowRecord, house_rules: str) -> dict`. It's Portal-shaped (`kind`, `job`, `brief`, `downloads`) and parses with `editor.portal.parse_claim`.
  - `downloads[].url` are absolute paths into `<show>/recordings/` and `<show>/packages/`.
  - It raises `claims.ClaimError(reason)` when the show has no v1 bundle, a source recording or package isn't in the corpus, or the job has no `sourcePaths`.
  - The output paths name a bench folder: `Package Storage/Shows/<date>/bench/...`. They're only used by the fake Portal.
  - CLI `bench claims` writes `<show>/bench/claim.json` per show and prints the skipped shows with their reason.

- [ ] **Step 1: Write the failing tests.**
  - A fake show folder and record, with one recording and one package in the corpus, give a claim that `parse_claim` accepts. Its brief has `version` 1, `kind` "edit", the job's `sourcePaths`, and downloads pointing at the local files.
  - A missing package raises `ClaimError` naming the file.
  - No v1 bundle raises `ClaimError("no v1 bundle")`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Brief fields come from the v1 `brief.json` where the Portal sent them: anchors, announcements, submissions, pastCards, roster, filmedOn, note and recomposite.
  - `packages` are rebuilt as `{title, nasPath, toss}`, joining the v1 brief's package titles to the editor.log downloads.
  - `inventory` also writes `house_rules.md`, the current house rules (read-only query).
- [ ] **Step 4: Run the tests** (expected PASS). Then `uv run python -m bench claims`.
  - Expected: a claim for each show with an editor job (10). 10-21's fixture claim is copied to `<corpus>/2026-10-21/bench/claim.json`, with its package paths moved to the corpus.
  - Any skip prints a reason.
- [ ] **Step 5: Commit** with `feat(bench): rebuild each show's first-edit claim from the corpus`.

### Task 4: Run the editor on a show, within a budget

**Files:**
- Create: `bench/run.py` (orchestrator), `bench/run_one.py` (one run, in its own process), `bench/ledger.py`, `tests/bench/test_run.py`
- Modify: `bench/__main__.py` (`run` subcommand)

**Interfaces:**
- Consumes: `<show>/bench/claim.json`; `tests.test_golden.FakePortal` / `LocalDrive`; `editor.runner.run_job`. `run_one` reuses the November driver's `scrub_env`, `make_data_dir`, `restore_codex_auth` and `patch_backends` (`experiments/model-bench/one.py`), moved into `run_one.py` with the Claude path dropped.
- Produces:
  - `SETUPS = {"sol-low": ("gpt-6.2-sol", "low"), "sol-medium": ("gpt-6.2-sol", "medium")}`.
  - `run.plan(shows, setups, repeat, runs_dir) -> list[RunSpec]`, where `RunSpec(show, setup, n, dir)`. It skips any dir that already has `result.json`, and with `retry=True` a failed one is re-planned.
  - `ledger.start(ledger_csv, spec) -> int` appends `started_at, show, setup, n, host` under an exclusive `fcntl.flock` and returns the new total. `ledger.count(ledger_csv) -> int`.
  - `run.execute(specs, budget=110, hard_stop=130, over_budget=False)`. It refuses a run that would take the total past `budget` unless `over_budget`, and never goes past `hard_stop`. It starts `python -m bench.run_one <claim> <setup> <dir>` per spec with a 90-minute timeout. A killed or timed-out run writes `result.json` with `status` "TIMEOUT" or "CRASHED".
  - Run dir: `<corpus>/runs/<set>/<show>-<setup>-<n>/`, holding `result.json`, `jobs/…`, `data/codex-home/…`, `nas/…` and `stdout.log`.
  - CLI: `bench run --set NAME --shows dev|all|<dates> --setup sol-medium [--repeat N] [--retry] [--over-budget] [--dry-run]`. `--dry-run` prints the plan and the budget after it.

- [ ] **Step 1: Write the failing tests.**
  - `plan` skips a dir that has `result.json` and re-plans a failed one only with `retry`.
  - Two `ledger.start` calls from two processes (`multiprocessing`) give totals 1 and 2, in either order.
  - `execute` with a fake starter refuses the 111th run without `over_budget` and the 131st even with it.
  - A starter that times out leaves `result.json` with `status` "TIMEOUT", and the run is counted.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** The ledger line is written before the process starts, so a crash still counts.
- [ ] **Step 4: Run the tests** (expected PASS). Then `uv run python -m bench run --set smoke --shows 2026-10-21 --setup sol-medium --dry-run`. Expected: a plan of 1 run, with the budget at 0 → 1.
- [ ] **Step 5: Commit** with `feat(bench): run the editor on corpus shows within a run budget`.

### Task 5: Score a run against its show's key

**Files:**
- Create: `bench/score.py`, `bench/prices.py` (moved from `experiments/model-bench/score.py`, gpt-6.2-sol only), `tests/bench/test_score.py`

**Interfaces:**
- Consumes: a run dir (Task 4), or an extracted debug bundle laid out the same way (`show/edl.json`, `show/check/verify.json`, `result.json`); `golden/expected.json` and `golden/claim.json`; `timings.stages`; codex session files under `data/codex-home/sessions` for cost.
- Produces:
  - `score.score_run(run: Path, key: dict, claim: dict) -> dict`, with keys `airable`, `quality`, `cuts`, `cards`, `covers`, `flags`, `problems`, `minutes`, `stage_minutes`, `cost_usd` and `agent_requests`.
  - The rules are the November ones (`experiments/model-bench/score.py` `score_run`), with these changes:
    - The full-marks window is `key["cut_tolerance_frames"]`, reaching zero at 180 frames.
    - For a hand key, cuts compare only `source` segments, matched by order of source position. A count mismatch scores each missing or extra take as 0, instead of the whole category.
    - Cards are scored against the claim's announcements. Covers count only when the key has `overlays`; otherwise the 10 points come from names only.
    - "intro/outro first/last" checks the first and last segment's `path` against the claim's intro and outro names.
    - A key with `"verified": false` adds the note "key unverified" but still scores.

- [ ] **Step 1: Write the failing tests.** Build small run dirs and keys in `tmp_path`.
  - A run whose cuts are 30 frames off scores full cut marks on an editor key and less than 40 on a hand key.
  - A missing `edl.json` gives `airable` False and `quality` 0.
  - An extra take on a hand key loses that take's share only.
  - `stage_minutes` comes from a run's `editor.log`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.** Keep `card_score`, `facts` and `frame_score` as they were.
- [ ] **Step 4: Run the tests** (expected PASS). Then score 10-21's November run dirs, if they're still on disk (`~/InFocusEditor/bench-*`). Expected: the gpt-6.2-sol medium run scores within 2 points of the November table.
- [ ] **Step 5: Commit** with `feat(bench): score a run against its show's answer key`.

### Task 6: Report, baseline and ship gate

**Files:**
- Create: `bench/report.py`, `tests/bench/test_report.py`
- Modify: `bench/__main__.py` (`report` subcommand)

**Interfaces:**
- Consumes: `score.score_run` over every run dir in a set; `split.json`; `ledger.count`.
- Produces:
  - `report.table(rows, held_out) -> str` (markdown). Held-out rows show only show, setup, `airable` and status.
  - `report.gate(baseline: dict[str, dict], candidate: dict[str, dict]) -> tuple[bool, list[str]]`, keyed by show. It applies the ship gate from Global Constraints and returns the reasons it fails.
  - CLI `bench report --set NAME [--save-baseline] [--against baseline]`. It writes `<corpus>/runs/<set>/report.md`; `--save-baseline` copies the scored rows to `<corpus>/runs/baseline.json`; the agent-run count and budget go in the footer.
- [ ] **Step 1: Write the failing tests.**
  - A held-out row's quality, problems and card notes never appear in `table` output, including when it crashed with a message.
  - `gate` fails when a show stops airing, when one drops 1.6 points, and when the mean drops. It passes on an equal mean with lower minutes.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the tests** (expected PASS).
- [ ] **Step 5: Commit** with `feat(bench): reports, baseline and the ship gate`.

### Task 7: Baseline on this Mac

The spec planned the baseline on the studio Mac. There, the bench needs the 36 GB corpus and runs longer than the remote shell's 30-minute limit, and test jobs need the Portal flag (Task 8). So the baseline runs here, on the same release and model. The studio Mac's time per stage comes from Task 2's real semester logs.

- [ ] **Step 1:** `uv run python -m bench run --set baseline --shows all --setup sol-medium --dry-run`. Expected: about 11 runs, budget 0 → 11.
- [ ] **Step 2:** Run it for real, overnight, in the background. Then `uv run python -m bench report --set baseline --save-baseline`.
- [ ] **Step 3: Goal 1.**
  - Every crash or timeout gets a cause.
  - A bug in the editor gets a failing test in `tests/` first, then the fix, as its own commit (`fix: …`), then a re-run of that show (`--retry`).
  - A failure caused by the bench (claim, environment) gets the bench fixed instead.
- [ ] **Step 4:** Copy the baseline table (dev and rest shows only) into SUMMARY.md, under "Baseline". Commit any editor fixes, and the report code if it changed.

### Task 8: Portal test-job flag (PR on infocus-portal)

**Repo:** `~/Documents/GitHub/infocus-packages`, new branch `feat/show-edit-test-jobs`. Vitest; schema through `prisma db push`, with a hand-written idempotent SQL record in `prisma/migrations/<timestamp>_show_edit_test_jobs/`.

The editor needs no change: the claim looks normal, and the output paths come from the brief.

**Changes:**
- **Schema:** `ShowEditJob.isTest Boolean @default(false)`, added to `showEditView` and `ShowEditView`.
- **Creating test jobs:** `scripts/create-test-show-edit.ts` (super admin, run locally with the DIRECT_URL) creates a QUEUED job with `isTest: true`, given a date and Drive `sourcePaths`. No producer route can set the flag. `redoShowEdit` copies it.
- **Output paths:** `outputPaths` puts a test job's output and poster under `Package Storage/Shows/_test/<date>/`.
- **Skipped for test jobs:**
  - `attachEditedShow`, `autoPublish` and the remember-fix house-rules write in `completeShowEdit`;
  - every `notifyShowEdit*` call (complete, fail, requeue-fail);
  - `approveShowEdit` (refused);
  - `runShowEditEscalations` and `runShowEditReminders`;
  - `pastShowCards` and `latestEditDetails`.
- **Excluded from the real-job checks:** `refuseUnfinishedJob`, the auto-start "existing job" check, `showEditState` and `showEditSummary` all ignore test jobs.

- [ ] **Step 1:** One failing Vitest test per path above, in the existing files listed by the Portal map: `tests/show-editor.test.ts`, `show-editor-escalation-run.test.ts`, `show-editor-notify.test.ts`, `show-editor-past-cards.test.ts`, `show-editor-summary.test.ts`, `show-publishing.test.ts`. Each asserts that a job with `isTest: true` causes no publication upsert, notice, escalation or real-job interference.
- [ ] **Step 2:** `npm test`. Expected: the new tests fail.
- [ ] **Step 3:** Implement the changes above.
- [ ] **Step 4:** `npm test && npm run typecheck && npm run lint`. Expected: PASS.
- [ ] **Step 5:** Commit, push the branch, open the PR. **Stop: merging, `db push` and deploying wait for the user's OK.**

### Task 9: One test job on the studio Mac (after Task 8 is deployed)

- [ ] **Step 1:** With the user's OK, copy one dev show's recordings (12-04: three cameras) from `#recycle` into `Shows/_test/` on Drive. This is a server-side `cp` over ssh, and the only write to the NAS in this plan.
- [ ] **Step 2:** Run `scripts/create-test-show-edit.ts --date 2026-12-04 --sources …` from the Portal repo.
- [ ] **Step 3:** Wait for the studio Mac to finish (poll the job row read-only). Pull its debug bundle from `Package Storage/Shows/2026-12-04/editor-logs/`, extract it into `<corpus>/runs/testjob-<release>/2026-12-04/`, and score it with `bench report --set testjob-<release>`.
- [ ] **Step 4:** Confirm that no `ShowPublication` row changed and no notice went out. Check the publication's `updatedAt` and the job's notification fields, read-only.
