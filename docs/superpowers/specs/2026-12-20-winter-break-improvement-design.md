# Winter-break improvement program: design

Date: 2026-12-20. Window: winter break, about two weeks, with the studio Mac free of real jobs.

## Why

The editor works, but nobody can say how well across the whole semester. Quality has been judged one show at a time,
mostly by producers sending fixes or giving up and editing by hand (12-11 was finished in Resolve). The November model
bench scored only one show (10-21), so cheaper models could not be judged fairly, and nothing measures where the
minutes of a real job go.

The user wants major improvements in quality, speed and cost, in that order of care: **first make sure it works on the
Mac**, then use the break to test rigorously and improve. The semester's own history (every show we edited, its debug
logs, the producers' fix requests and what actually aired on YouTube) is the material to learn from.

## Goals

1. **It works on the studio Mac.** The current release edits every semester show on PH-LAB-INFOCUS-M04, through the
   same path a producer's job takes, without crashing, timing out or needing a hand edit for a reason code could catch.
2. **A semester corpus.** One folder per show we edited: raw recordings, brief, every job version's debug bundle, the
   producer conversation, and the video that was scheduled on YouTube.
3. **An answer key per show,** built from the aired YouTube video, so a run can be scored on any show, not only 10-21.
4. **A bench** that runs the real editor on every corpus show, unattended overnight, on either Mac, and reports per show:
   airable or not, a quality score against the answer key, wall-clock time per stage, and token cost.
5. **Improvements in rounds:** quality, then speed, then model and cost. A change ships only if the bench says it is no
   worse on any show and better on some.
6. **Pick between gpt-6.2-sol low and medium** as the Codex default. No other model or effort is tested (user's
   decision, 2026-12-20).

## Non-goals

- Fine-tuning a model. Plan subscriptions can't be fine-tuned and a semester is a few dozen shows. "Learning from the
  semester" means tests, code, skill and house-rule changes driven by the data.
- Portal UI changes beyond what a test job needs.
- Testing any model other than gpt-6.2-sol low and medium: no Luna, no Astra, no Claude or Grok runs. The Claude
  fallback stays as it is.
- Large run matrices. Testing is capped (see Run budget).
- New editing features producers haven't asked for.

## Anti-goals (a failure even if it technically works)

- Anything in the bench schedules, publishes or notifies producers. Test jobs must never reach YouTube or anyone's inbox.
- Writing to the Portal's production database or Drive, except the test jobs of step 6 (approved by the user).
  Collecting the corpus and running the bench only read.
- Tuning to the answer key so hard that a show the bench has never seen gets worse (overfitting to one semester).
- Sending show footage, student names or producer messages to any outside service other than the AI backends the
  editor already uses.
- A release at the end of break that is faster or cheaper but airs worse cuts.

## Constraints

- **AI runs on subscriptions, not API keys.** Codex (ChatGPT plan) is first, Claude second, Grok third. "Cost" means plan
  usage; the bench reports API-equivalent dollars from token counts as a comparable number (the 11-18 bench's price table
  and method in `experiments/model-bench/score.py`).
- **Today's setup:** Codex gpt-6.2-sol medium (v0.2.34, from the 11-18 bench: airable in 10.5 min, about $1.39 on 10-21).
  Fallback Claude Sonnet 5.5 high failed that bench and costs about 6× more. GPT-6.3 Astra (out 2026-12-11) is priced
  at $8/$40 per million tokens, 4× Sol, so it is a quality candidate, not a cost saver.
- **Run limit** 75 minutes (`run_timeout_minutes`).
- **Machines:** this Mac (M5 Max, 64 GB, about 268 GB free) and the studio Mac M04 (Codex from the Homebrew cask, user
  `student`). The corpus video must fit on whichever Mac runs the bench; budget for it before downloading.
- **Data sources:**
  - Portal (repo `infocus-portal`, checked out at `~/Documents/GitHub/infocus-packages`): `ShowEditJob` (versions,
    `conversation` with every producer fix and editor reply, `decisions`, `checks`, `needsReview`, `costUsd`,
    timings, `error`), `ShowManualEdit` (shows marked as hand-edited), `ShowPublication` (`videoId` of what was
    scheduled on YouTube, `nasPath` of the uploaded file), house rules in `ShowEditorSettings`. Read-only.
  - Drive: raw recordings under `Shows/`, each run's debug bundle (`debugLogPath`), each version's output.
  - YouTube: the scheduled video, by `videoId` (`yt-dlp` is installed).
- **Existing code to build on:** the November bench (`experiments/model-bench/`, untracked: `run.py`, `one.py`,
  `score.py`), fixtures in `~/InFocusEditor/fixtures`, the golden test (`tests/test_golden.py`), `editor/sync.py`
  (audio envelopes and FFT cross-correlation), `verify_render.py`, `check_render.py`.
- Repo conventions: `uv`, pytest, small files, conventional commits, releases via `scripts/release.sh`.

## Approaches considered

**Where tests run**
- A. This Mac only, with a fake Portal. Fast, but never exercises the studio Mac's installed tools, accounts or service.
- B. The studio Mac only, through the real Portal, as test jobs. Most realistic, slow, needs a Portal change.
- **C. Both (chosen).** One bench runs on either Mac across all shows overnight; each release candidate also runs one
  real test job on M04 through the Portal. Nightly runs catch regressions; the test job proves "works on the Mac".

**How the answer key is built**
- **A. Automatic alignment (chosen).** Match the aired YouTube audio to the raw recording to recover each kept span's
  in and out points; sample frames to recover which graphics, covers and name bars aired. Spot-check a few shows by eye,
  then trust it.
- B. Hand-labelled edits. Exact but hours per show; not feasible for a semester.

**How lessons get in**
- A. Mostly skill and house-rule edits. Cheap, but still relies on model judgment, which is what cheap models get wrong.
- B. Mostly code. Robust, but taste calls (which take reads better) don't code well.
- **C. Mixed (chosen).** Anything measurable becomes code with a test (old name bars, intro and outro boundaries,
  levels, card facts, take order); taste stays in the skill and house rules. Code is also what lets a cheaper model
  hold quality.

The user left all three choices to the builder ("up to u"); these are the builder's picks.

## Design

### Phase 1: semester corpus and answer keys

1. **Inventory.** A script reads the Portal (read-only) and writes one table: every show date this semester, its jobs
   and versions, fix rounds, hand-edit flag, publication and `videoId`, cost, run times, failure reasons.
   Output: `corpus/inventory.csv` and a short written summary.
2. **Collect.** Per show, `corpus/<date>/`: recordings, `brief.json`, all debug bundles, `conversation.json`, the aired
   video, and the house rules in force at the time if known.
3. **Feedback taxonomy.** Every producer fix request and every reason a show was hand-edited is sorted into kinds
   (cut placement, take choice, card wording or facts, name bar, old graphic showing, audio, green screen / seating,
   intro or outro, timing, other). Output: counts per kind, with links to the shows. This ranks the quality work.
4. **Answer keys.** For each show, align the aired video to the recordings with `editor/sync.py`-style envelopes:
   find each aired span's source file and in/out frame, and mark aired spans with no source match (packages, intro,
   outro, inserted graphics). Then sample frames inside each span to record which graphics and name bars aired.
   Output: `corpus/<date>/golden/expected.json` in the same shape as 10-21's, plus a confidence per span. Shows whose
   alignment confidence is low are listed for a by-eye check, and so are 3 shows picked at random.

### Phase 2: bench and baseline

5. **Bench.** Generalise the November bench from one show to the corpus: `bench run --shows … --setups … --repeat N`,
   resumable, one run per process. Scoring keeps the 11-18 rules (airable pass/fail; quality out of 100: cuts 40,
   cards 40, covers/names 10, self-flags 10) and adds green-screen and multicam checks where the show needs them.
   Every run records time per stage (prepare, analyze, agent, graphics, render, check, verify) and token usage.
   The report is one table per run set plus a comparison against a saved baseline.
6. **Test jobs on M04.** A way to run a real job on the studio Mac through the Portal that can never be scheduled,
   published or announced: a test flag on the job, honoured by the Portal's publishing and notification code. There is
   no staging Portal, so this is a change to the live Portal; the user approved it (2026-12-20). It goes in as a
   reviewed pull request on `infocus-portal`, merged and deployed only with the user's OK. A test job must not create a
   `ShowPublication` row (one per `showDate`) or touch a real job of the same date.
7. **Baseline.** Today's release (gpt-6.2-sol medium) on every corpus show, once, on M04. Fix whatever breaks
   first: this is goal 1.

### Phase 3: improvement rounds

8. **Quality.** Work down the feedback taxonomy. Each fix kind that code can check becomes a failing test first, then a
   change (code, skill or house rule) that makes it pass, then a bench run across all shows.
9. **Speed.** Work from the stage timings. Candidates to check against the numbers, not assume: hardware encoding,
   analysing separate camera files in parallel, reusing analysis between an edit and its fix runs, cutting agent turns
   spent on work a script could do.
10. **Model and cost.** With more of the judgment in code, compare gpt-6.2-sol low against medium on the dev set,
    2 runs each. Pick from airable rate first, then quality, then time, then plan usage. Most of the cost saving is
    expected to come from fewer agent turns (work moved into scripts), not from the model.
11. **Release.** Each round that wins ships as a normal release after a test job passes on M04.

### Linux, for speed (added 2026-12-20 at the user's request: "use Linux if possible")

**Decided 2026-12-20: dropped.** There is no Linux machine with an NVIDIA GPU, and a cloud GPU would send footage
outside. Speed work stays on the Mac (step 2 below). The rest of this section records why, for later.

What Linux can and can't speed up:
- **It can't speed up the agent.** The agent's thinking runs on OpenAI's servers whatever the editor runs on.
- **It can speed up local compute:** analysis, green-screen mattes, seating, render and encode. That only helps if a
  Linux machine is faster at them than the M5-class Macs, which mostly means an NVIDIA GPU (NVENC encoding, CUDA
  matting and pose models).
- **The cost of moving:** seven Swift scripts use Apple Vision (`anchor_matte`, `personmatte_video`, `arm_poses`,
  `face_boxes`, `face_marks`, `qr_codes`, `mouth_video`). Each needs a Linux replacement (for example a
  MediaPipe, ONNX or CUDA matting model) that matches its output on the corpus. Install, launchd, the guard, the setup
  app and the sleep and power handling are also macOS-only.

Plan:
1. **Measure first.** The baseline's per-stage timings give the local-compute share of each job, per recording kind.
2. **Speed up on the Mac first,** since it's cheaper: parallel analysis, hardware encode, reusing analysis between an
   edit and its fixes.
3. **A Linux spike, if a machine is available:** run the local-compute stages (analysis, matting, render) on it as an
   offloaded worker the Mac calls, not a full port. Compare time and output against the Mac on the dev set's
   green-screen and ISO shows. The Mac stays the editor; Linux is a compute helper.
4. **Go or no-go by numbers:** keep Linux only if it cuts total job time on green-screen shows by at least 25% and the
   replacement mattes score the same on the corpus. Otherwise drop it and write down why.

The footage must stay on hardware the school or the user controls. Renting a cloud GPU would send student footage
to an outside service, which this design rules out unless the user approves it.

### Holding out shows

To guard against overfitting, about a quarter of the corpus is held out. Held-out shows still run in the baseline
for goal 1, but only their pass/fail for crashes and timeouts is shown; their quality scores and the answer keys stay
unread until the final check at the end of break. *(Builder's call.)*

### Answer keys that are the editor's own cut

When producers aired the editor's version unchanged, the answer key is the old editor's output, which is acceptable
but not necessarily best. Those shows count fully for airable and for graphics and cards, but their cut score uses a
looser tolerance (full marks within 1 s rather than 15 frames), so a different, reasonable cut is not punished.
Shows where producers changed the cut keep the strict tolerance, since a human decided there. *(Builder's call.)*

### Ship gate

A change is checked on the dev set, one run per show. It passes when every dev show that aired at baseline still airs,
no show's quality drops more than 1.5 points, and the mean is higher (or equal with faster time or lower plan usage).
A show that fails or drops gets one re-run before the change is rejected, since runs vary. *(Builder's call.)*

### Run budget

Testing is kept small (user's decision). A full agent run is one edit of one show. Plan for about **110 runs over the
break**, and stop to ask before going past 130:

| What | Runs |
|---|---|
| Baseline, every show once on M04 | about 30 |
| Improvement rounds: about 6 rounds × a dev set of 6 shows, plus re-runs | about 40 |
| Sol low vs medium: dev set × 2 setups × 2 runs | 24 |
| Final check, held-out shows with the chosen setup | about 8 |
| Test jobs through the Portal, one per release | 3–5 |

The **dev set** is 6 non-held-out shows covering each recording kind (program feed, ISO cameras, green screen) and the
feedback kinds that came up most. Work that needs no agent (scripts, scoring, alignment, analysis speed) is tested by
running the scripts alone, which costs no plan usage. The bench keeps a running count of agent runs in its report.

## Left to the builder

- Corpus location on disk, file formats of the inventory and report, bench CLI shape.
- Alignment method details (window sizes, thresholds, how frames are compared).
- Which held-out shows, as long as each recording kind (program feed, ISO, green screen) is represented on both sides.
- The order of fixes inside each round.
- Whether the bench lives under `experiments/` or becomes a real module with tests.
