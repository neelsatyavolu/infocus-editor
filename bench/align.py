"""Where each stretch of an aired show came from, by matching loudness envelopes (1 kHz, editor/sync.py).

1. A 3 s window slides over the aired envelope in 0.5 s steps. Each window first tries the previous window's
   source and offset (normalized correlation ≥ 0.8); otherwise it is compared with every source at every lag
   (normalized cross-correlation from a cached FFT of the source) and keeps the best at ≥ 0.6. Quiet windows
   carry the previous match. A window that matches nothing is `unknown`.
2. Consecutive windows with the same source and offsets within 40 ms form a run.
3. Each boundary between two runs is placed to the sample: each side's source is fitted to the aired audio
   (gain and level) on the run's own stretch, and the cut c maximises how well samples before c fit the left
   run and samples after c fit the right one (an `unknown` side predicts the mean, with its error halved).
4. A run of a single window below 0.8 is a chance match across a cut and becomes `unknown`; spans under 0.5 s
   are folded into their neighbours.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from editor.sync import ENV_RATE, envelope, read_audio

WIN_S, HOP_S = 6.0, 0.5
KEEP, ACCEPT, UNKNOWN_SCORE = 0.8, 0.7, 0.5
MERGE_S, MIN_SPAN_S = 0.04, 0.5
QUIET = 0.05  # a window whose spread is under 5% of the show's is too quiet to judge


@dataclass(frozen=True)
class Span:
    aired_start_s: float
    aired_end_s: float
    source: str
    source_start_s: float
    confidence: float


@dataclass
class _Run:
    source: str | None
    offset: int  # source index minus aired index, in samples
    first: int  # aired index of the first window
    last: int  # aired index of the last window
    scores: list[float]


def envelope_of(path: Path) -> np.ndarray:
    samples = read_audio(path, seconds=10_800)
    if samples is None or not samples.size:
        raise ValueError(f"{path}: no audio")
    return envelope(samples)


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) != len(b) or not len(a):
        return -1.0
    a, b = a - a.mean(), b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 1e-12 else 0.0


class _Source:
    def __init__(self, env: np.ndarray, win: int):
        self.env = env
        self.win = win
        self.n = 1 << int(np.ceil(np.log2(len(env) + win)))
        self.spec = np.fft.rfft(env, self.n)
        c1 = np.concatenate([[0.0], np.cumsum(env)])
        c2 = np.concatenate([[0.0], np.cumsum(env * env)])
        if len(env) >= win:
            s1, s2 = c1[win:] - c1[:-win], c2[win:] - c2[:-win]
            self.spread = np.sqrt(np.maximum(s2 - s1 * s1 / win, 1e-18))
        else:
            self.spread = np.zeros(0)

    def best(self, window: np.ndarray) -> tuple[int, float]:
        """(lag, ncc) of the best match of a zero-mean window anywhere in this source."""
        if not len(self.spread):
            return 0, -1.0
        corr = np.fft.irfft(np.conj(np.fft.rfft(window, self.n)) * self.spec, self.n)[:len(self.spread)]
        ncc = corr / (np.linalg.norm(window) * self.spread)
        k = int(np.argmax(ncc))
        return k, float(ncc[k])


def _window_matches(aired: np.ndarray, sources: dict[str, _Source], win: int, hop: int):
    starts = list(range(0, max(len(aired) - win, 0) + 1, hop))
    if starts and starts[-1] + win < len(aired):
        starts.append(len(aired) - win)
    spread = float(np.std(aired)) or 1.0
    prev: tuple[str | None, int] = (None, 0)
    out = []
    for i in starts:
        w = aired[i:i + win]
        if float(np.std(w)) < QUIET * spread:
            out.append((i, prev[0], prev[1], None))
            continue
        name, off = prev
        if name is not None and 0 <= i + off <= len(sources[name].env) - win:
            score = _ncc(w, sources[name].env[i + off:i + off + win])
            if score >= KEEP:
                out.append((i, name, off, score))
                continue
        w0 = w - w.mean()
        best = max(((n, *s.best(w0)) for n, s in sources.items()), key=lambda t: t[2], default=(None, 0, -1.0))
        if best[0] is not None and best[2] >= ACCEPT:
            prev = (best[0], best[1] - i)
            out.append((i, best[0], best[1] - i, best[2]))
        else:
            prev = (None, 0)
            out.append((i, None, 0, best[2]))
    return out


def _runs(matches, merge: int) -> list[_Run]:
    runs: list[_Run] = []
    for i, name, off, score in matches:
        if runs and runs[-1].source == name and (name is None or abs(runs[-1].offset - off) <= merge):
            runs[-1].last = i
            if score is not None:
                runs[-1].scores.append(score)
        else:
            runs.append(_Run(name, off, i, i, [] if score is None else [score]))
    return runs


def _drop_weak(runs: list[_Run]) -> list[_Run]:
    """A run of one window below KEEP is a chance match across a cut: make it unknown and rejoin neighbours."""
    out: list[_Run] = []
    for r in runs:
        if r.source is not None and len(r.scores) <= 1 and max(r.scores, default=0.0) < KEEP:
            r = _Run(None, 0, r.first, r.last, [])
        if out and out[-1].source is None and r.source is None:
            out[-1].last = r.last
        else:
            out.append(r)
    return out


def _drop_straddles(aired: np.ndarray, runs: list[_Run], sources, win: int, hop: int) -> list[_Run]:
    """An unknown run between two matched runs whose cuts cross is only windows straddling one cut: drop it."""
    out: list[_Run] = []
    i = 0
    while i < len(runs):
        r = runs[i]
        if out and r.source is None and i + 1 < len(runs) and out[-1].source is not None \
                and runs[i + 1].source is not None:
            into = _cut(aired, out[-1], r, sources, win, hop)
            outof = _cut(aired, r, runs[i + 1], sources, win, hop)
            if outof - into < MIN_SPAN_S * ENV_RATE:
                i += 1
                continue
        out.append(r)
        i += 1
    return out


def _fit_error(aired: np.ndarray, run: _Run, sources: dict[str, _Source], lo: int, hi: int,
               win: int) -> np.ndarray:
    """Per-sample squared error of the aired audio over [lo, hi) as predicted by this run's source.

    The prediction is a*src + b, fitted on the run's own confident stretch (the processed aired audio has a
    different level). An `unknown` side predicts the local mean, with its error halved, so a source has to
    explain over half the variance to win a sample.
    """
    seg = aired[lo:hi]
    if run.source is None:
        return UNKNOWN_SCORE * (seg - seg.mean()) ** 2
    src = sources[run.source].env
    idx = np.arange(lo, hi) + run.offset
    ok = (idx >= 0) & (idx < len(src))
    pred = np.where(ok, src[np.clip(idx, 0, len(src) - 1)], 0.0)
    end = min(run.last + win, len(aired))
    before, after = (run.first, min(lo, end)), (max(hi, run.first), end)  # the run's stretch outside [lo, hi)
    fit_range = max(before, after, key=lambda r: r[1] - r[0])
    if fit_range[1] - fit_range[0] < ENV_RATE:  # under a second outside: fit on the whole run
        fit_range = (run.first, end)
    fit = slice(*fit_range)
    x = src[np.clip(np.arange(fit.start, fit.stop) + run.offset, 0, len(src) - 1)]
    a, b = np.polyfit(x, aired[fit], 1) if np.std(x) > 0 else (0.0, float(aired[fit].mean()))
    err = (seg - (a * pred + b)) ** 2
    return np.where(ok, err, np.inf)


def _cut(aired: np.ndarray, left: _Run, right: _Run, sources, win: int, hop: int) -> int:
    lo = max(left.first, left.last - hop)
    hi = min(len(aired), right.first + win + hop)
    if hi <= lo:
        return right.first
    left_err = _fit_error(aired, left, sources, lo, hi, win)
    right_err = _fit_error(aired, right, sources, lo, hi, win)
    gain = np.nan_to_num(right_err - left_err, posinf=1e6, neginf=-1e6)  # > 0 where the left side fits better
    prefix = np.concatenate([[0.0], np.cumsum(gain)])
    return lo + int(np.argmax(prefix))


def _fold_short(spans: list[Span], merge_s: float) -> list[Span]:
    out: list[Span] = []
    for s in spans:
        if out and s.aired_end_s - s.aired_start_s < MIN_SPAN_S:
            out[-1] = Span(out[-1].aired_start_s, s.aired_end_s, out[-1].source, out[-1].source_start_s,
                           out[-1].confidence)
            continue
        if out:
            p = out[-1]
            same = p.source == s.source and abs((p.source_start_s - p.aired_start_s)
                                                - (s.source_start_s - s.aired_start_s)) <= merge_s
            if same or p.aired_end_s - p.aired_start_s < MIN_SPAN_S:
                start_src = p.source_start_s if same else s.source_start_s - (s.aired_start_s - p.aired_start_s)
                keep = p if same else s
                out[-1] = Span(p.aired_start_s, s.aired_end_s, keep.source, start_src,
                               max(p.confidence, s.confidence))
                continue
        out.append(s)
    return out


def align(aired: np.ndarray, sources: dict[str, np.ndarray], rate: int = ENV_RATE) -> list[Span]:
    win, hop = int(WIN_S * rate), int(HOP_S * rate)
    srcs = {n: _Source(e, win) for n, e in sources.items()}
    runs = _drop_weak(_runs(_window_matches(aired, srcs, win, hop), int(MERGE_S * rate)))
    if not runs:
        return []
    runs = _drop_straddles(aired, runs, srcs, win, hop)
    bounds = [0]
    for a, b in zip(runs, runs[1:]):
        bounds.append(min(max(_cut(aired, a, b, srcs, win, hop), bounds[-1]), len(aired)))
    bounds.append(len(aired))
    spans = []
    for run, start, end in zip(runs, bounds, bounds[1:]):
        if end <= start:
            continue
        name = run.source or "unknown"
        src_start = (start + run.offset) / rate if run.source else 0.0
        conf = float(np.median(run.scores)) if run.source and run.scores else 0.0
        spans.append(Span(start / rate, end / rate, name, src_start, conf))
    return _fold_short(spans, MERGE_S)
