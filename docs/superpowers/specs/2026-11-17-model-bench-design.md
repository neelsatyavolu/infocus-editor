# Overnight model benchmark: design

Date: 2026-11-17

## Why

New models are out (GPT-6.2 Sol, GPT-6 Luna, Claude Haiku 5.5). The editor runs Codex on gpt-6.1-sol low with Claude
Sonnet 5.5 high as the fallback, chosen in the 2026-10-23 bake-off. We want the setup that produces an **airable**
cut fastest and cheapest, and a rough quality score to choose between setups that all air.

## Goals

- Run every model × effort on one real show, overnight, on this Mac, with no one watching.
- For each run, record: airable (yes/no), quality score, wall-clock time and accurately calculated API-price cost.
- In the morning, show a ranked table and recommend a new default (or keep the current one).

## Non-goals

- Changing the production model or effort. That's a separate decision after we've read the results.
- Several runs per setup. One pass per setup tonight. Re-running the best 2–3 is a follow-up.
- Testing multicam switching. That needs a separate golden case.

## The matrix (17 runs, one at a time, cheapest first)

| Order | Backend | Model | Efforts |
|---|---|---|---|
| 1 | Codex | gpt-6-luna | low, medium, high, xhigh |
| 2 | Claude | claude-haiku-5-5 | low, medium, high, xhigh |
| 3 | Codex | gpt-6.1-sol | low (baseline, today's default) |
| 4 | Codex | gpt-6.2-sol | low, medium, high, xhigh |
| 5 | Claude | claude-sonnet-5-5 | low, medium, high, xhigh |

The max effort is skipped. Before starting, a quick check confirms that each model ID and effort is accepted. A setup
the CLI rejects is recorded as "unsupported", not as a failure.

## Show

Fixture `~/InFocusEditor/fixtures/2026-10-21`. It's the only show with an approved full edit (`golden/expected.json`:
10 segments, 4 covers, intro/outro boundaries), so it's the only one where a cut can be checked. 10-22 and 11-18 have no
approved edit. The 10-21 ISO case only tests camera switching.

## Scoring

**Airable (pass/fail).** All of these must hold:
- The job reaches REVIEW.
- `verify.json` passes.
- The segment kinds and order match the approved edit. The first segment is the package intro and the last is the outro.
- No source segment crosses `intro_end` or `outro_start`.
- `coversClean` is true, and anchor peaks are at -6 dBFS ±0.3.

**Quality (0–100), for airable runs:**
- **Cuts (40):** mean and worst in/out distance in frames from the approved edit. Full marks within 15 frames, falling
  to 0 at 3 s.
- **Cards make sense (40).** The cards don't have to match the approved wording. Each card is scored against its
  announcement in the claim (semicolon-separated points):
  - Facts are kept: every date, time, room, number and URL in the announcement appears on the card.
  - Nothing is invented: no date, number, room or URL on the card that isn't in the announcement.
  - Each card is readable: no empty points, no cut-off words, and it fits the render.
  - The morning read: each card is graded **ok / off** by reading the rendered card. An "off" card scores 0
    regardless of the automatic checks.
- **Covers and names (10):** the number of covers is at least the approved edit's, and every name on a name bar is one of
  the brief's anchors.
- **Self-flags (10):** the score goes down when the run sets `needsReview` or flags decisions.

The baseline is gpt-6.1-sol low (today's default). The table also shows each run's score next to the baseline's.

## Speed and cost

- **Speed:** wall-clock time from claim to `complete`, plus agent-only time.
- **Cost:** recalculated per request from token counts with each model's published standard price, as checked on
  2026-11-17. The backends' own totals are not used:
  - gpt-6.1-sol / gpt-6.2-sol: $2 input, $0.10 cached, $2.50 cache write, $10 output. Over 272K input: $4 / $0.20 /
    $5 / $15.
  - gpt-6-luna: $0.10 input, $0.01 cached, $0.125 cache write, $0.50 output. Over 272K input: 2× the input and cache
    rates, 1.5× output.
  - claude-sonnet-5-5: $2 input, $2.50 5-minute cache write, $4 1-hour cache write, $0.10 cache read, $10 output.
  - claude-haiku-5-5: $0.10 / $0.125 / $0.20 / $0.01 / $0.50. Any request whose total input (counting cached
    tokens) is over 100K is billed at $0.50 / $0.625 / $1 / $0.05 / $2.50 for the whole request.
  - The rates are in one table in the bench code, with the source and date. Unit tests price known usage records.
  - Codex reads `token_usage_record`s from the rollout. Claude reads per-message `usage` from the session transcript,
    including the split between 5-minute and 1-hour cache writes.

## How it's built

- Model and effort are set per run through the environment variables `INFOCUS_BENCH_MODEL` and `INFOCUS_BENCH_EFFORT`,
  which the Codex and Claude backends read. When they aren't set, the backends behave exactly as they do today.
- Only one backend runs per run, so there's no fallback to another backend.
- `experiments/model-bench/run.py`:
  - Drives the matrix and reuses the golden test's FakePortal and LocalDrive setup.
  - Appends one row per run to `results.csv` and keeps each job folder.
  - Skips setups that already have a result, so a crash or restart picks up where it stopped.
  - Runs under `caffeinate`.
- `experiments/model-bench/score.py` computes airable, quality, speed and cost from the kept folders. It can be re-run
  after the morning read.
- Morning report: a table of airable runs ranked by cost and then speed, with quality and the baseline, the 2–3 closest
  calls to look at, and a recommendation.

## Left to the builder

The exact frame-to-score curve, the regexes that pull facts from the cards, and the CSV columns.
