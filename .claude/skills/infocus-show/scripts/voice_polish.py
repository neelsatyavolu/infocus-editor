"""Makes every anchor's microphone sound like the same good one, without sounding processed.

- live: which of the two channels really hold the voice (a dead one, or one wired backwards, is replaced)
- tone: a take whose mic is muffled, thin, boomy or sharp is brought to the edge of how natural speech is balanced;
  one inside that range isn't touched. Mics differed by up to 25 dB above 5 kHz over the fall of 2026.
- calm: a harsh "s" or a thump on the desk is turned down only while it lasts, only in its own part of the sound

All of it is worked out on the whole take with no delay, so the voice stays in sync to the sample.
"""
import numpy as np

SR = 48000
# Where the level of natural speech lies in each band, in dB under the whole of it (80 Hz to 9 kHz): the long-term
# average of speech (Byrne et al. 1994), widened to what the season's better mics gave. And how far a band may be moved.
BANDS = (((160, 300), (-12.0, -5.0), 4.0),
         ((300, 600), (-7.5, -2.5), 3.0),
         ((1200, 2500), (-14.0, -9.0), 3.0),
         ((2500, 5000), (-20.0, -15.0), 5.0),
         ((5000, 9000), (-30.0, -21.0), 8.0))
WHOLE = (80, 9000)
TONE_PASSES = 3
HOLD_HZ = 12000                # above this the top band's change carries on to the end
ESS = (4800, 11000)            # an "s"
ESS_UNDER_DB = 8.0             # ...is held this far under the voice's own level
ESS_MAX_DB = 9.0
THUMP = (20, 75)               # a hand or a mic on the desk: under the lowest voice
THUMP_FRAMES = 9               # its level is read over 45 ms: a couple of its slow waves
THUMP_OVER_DB = 9.0            # ...is what's this far over the voice's usual lows
THUMP_MAX_DB = 24.0
DEAD_DB = 20.0                 # one channel whose loudest moments are this far under the other's has no voice in it
LOUDEST = 99                   # ...the loudest hundredth of the take: a mic used for one sentence isn't dead
FRAME = 240                    # 5 ms


def _db(p):
    return 10 * np.log10(np.asarray(p, np.float64) + 1e-12)


def live(x):
    """Stereo with the voice on both sides: a dead channel gets the other's sound, and one wired backwards (it would
    cancel out on a phone or a classroom speaker) is turned round. Returns (sound, what was wrong or "")."""
    if not len(x):
        return x, ""
    n = max(1, len(x) // (SR // 20))                             # 50 ms at a time
    power = _db(np.percentile([(part.astype(np.float64) ** 2).mean(axis=0) for part in np.array_split(x, n)], LOUDEST, axis=0))
    if abs(power[0] - power[1]) > DEAD_DB:
        good = int(np.argmax(power))
        return np.repeat(x[:, good:good + 1], 2, axis=1), f"channel {2 - good} is dead"
    a, b = x[:, 0].astype(np.float64), x[:, 1].astype(np.float64)
    norm = np.sqrt((a * a).sum() * (b * b).sum())
    if norm > 0 and (a * b).sum() / norm < -0.5:
        return x * np.float32([1, -1]), "channel 2 is wired backwards"
    return x, ""


def balance(x):
    """How loud each of BANDS is over the whole take, in dB under WHOLE. Pauses hold too little to count, and leaving
    out quiet frames would leave out every soft "s" and make a clear mic look dull."""
    mono, n = x.mean(axis=1), 2048
    count = max(1, (len(mono) - n) // 1024 + 1)
    mono = np.pad(mono, (0, max(0, n - len(mono))))
    spec = np.abs(np.fft.rfft(np.stack([mono[i * 1024:i * 1024 + n] for i in range(count)]) * np.hanning(n), axis=1)) ** 2
    mean = spec.mean(axis=0)
    hz = np.fft.rfftfreq(n, 1 / SR)
    whole = _db(mean[(hz >= WHOLE[0]) & (hz < WHOLE[1])].sum())
    return [float(_db(mean[(hz >= lo) & (hz < hi)].sum()) - whole) for (lo, hi), _, _ in BANDS]


def tone(x):
    """(sound, dB per band): each band outside natural speech's range moved to its nearer edge, within its limit."""
    centres = np.log([80.0] + [np.sqrt(lo * hi) for (lo, hi), _, _ in BANDS] + [HOLD_HZ])
    moves, y = [0.0] * len(BANDS), x
    for _ in range(TONE_PASSES):                                # moving one band shifts its neighbours a little
        now = [float(np.clip(m + np.clip(have, lo, hi) - have, -most, most))
               for m, have, (_, (lo, hi), most) in zip(moves, balance(y), BANDS)]
        if max(abs(a - b) for a, b in zip(now, moves)) < 0.5:
            break
        moves = now
        values = [moves[0] / 2] + moves + [moves[-1]]
        y = _filtered(x, lambda hz: 10 ** (np.interp(np.log(np.maximum(hz, 20)), centres, values) / 20))
    return y, moves


def calm(x):
    """(sound, most dB an "s" was turned down, most dB a thump was)."""
    speech = _voice_db(x)
    x, ess = _held(x, ESS, speech - ESS_UNDER_DB, 0.75, ESS_MAX_DB)
    lows = _smooth(_envelope(_band(x, THUMP)), THUMP_FRAMES)
    talking = _envelope(x) > speech - 12
    usual = float(np.median(lows[talking])) if talking.any() else speech
    x, thump = _held(x, THUMP, max(usual, speech - 24) + THUMP_OVER_DB, 1.0, THUMP_MAX_DB, THUMP_FRAMES)
    return x, ess, thump


def polish(x):
    """(sound, notes for levels.json) for one take, already denoised and levelled."""
    x, moves = tone(x)
    x, ess, thump = calm(x)
    return x.astype(np.float32), {"tone_db": [round(m, 1) for m in moves], "ess_db": round(ess, 1),
                                  "thump_db": round(thump, 1)}


def _filtered(x, gain):
    """x through a zero-delay filter whose gain is `gain(hz)`."""
    n = len(x) + SR // 4                                        # room for the filter's tail, so it can't wrap round
    size = 1 << int(np.ceil(np.log2(n)))
    spec = np.fft.rfft(x, size, axis=0)
    return np.fft.irfft(spec * gain(np.fft.rfftfreq(size, 1 / SR))[:, None], size, axis=0)[:len(x)].astype(np.float32)


def _band(x, band):
    lo, hi = band

    def gain(hz):
        up = np.clip((np.log2(np.maximum(hz, 1)) - np.log2(lo)) * 4 + 0.5, 0, 1)
        down = np.clip((np.log2(hi) - np.log2(np.maximum(hz, 1))) * 4 + 0.5, 0, 1)
        return np.sin(up * np.pi / 2) ** 2 * np.sin(down * np.pi / 2) ** 2
    return _filtered(x, gain)


def _envelope(x):
    """Level in dB of every FRAME."""
    count = -(-len(x) // FRAME)
    p = np.pad((x.astype(np.float64) ** 2).mean(axis=1), (0, count * FRAME - len(x)))
    return _db(p.reshape(count, FRAME).mean(axis=1))


def _voice_db(x):
    """The level of the voice while it's talking: the mean of the louder half of the frames."""
    env = _envelope(x)
    return float(_db(np.mean(10 ** (env[env >= np.median(env)] / 10))))


def _smooth(db, frames):
    """The mean level over `frames` frames."""
    p = np.pad(10 ** (db / 10), frames // 2, mode="edge")
    return _db(np.convolve(p, np.ones(frames) / frames, mode="valid"))


def _held(x, band, most_db, strength, limit_db, frames=1):
    """x with `band` turned down by `strength` of whatever it is over most_db, up to limit_db, and the most it was."""
    part = _band(x, band)
    over = np.clip((_smooth(_envelope(part), frames) - most_db) * strength, 0, limit_db)
    if over.max() <= 0:
        return x, 0.0
    reach = frames // 2 + 1
    wide = np.lib.stride_tricks.sliding_window_view(np.pad(over, reach, mode="edge"), 2 * reach + 1).max(axis=1)
    wide = np.convolve(np.pad(wide, 2, mode="edge"), np.array([1, 2, 3, 2, 1]) / 9, mode="valid")    # no clicks
    at = np.arange(len(x)) / FRAME - 0.5
    down = 1 - 10 ** (-np.interp(at, np.arange(len(wide)), wide) / 20)
    return x - part * down[:, None].astype(np.float32), float(over.max())
