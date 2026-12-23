"""Choosing where to cut a continuous recording into lines.

The recogniser's word times are only approximate (they can be tens of ms off), so they are used as a
*hint*: the real speech edges are refined with short-time energy, and the cut is placed at the quietest
moment of the pause, with safety padding so that no word is ever clipped:

    tail kept after the last word  >= PAD_AFTER  (0.15 s) where the pause allows
    lead kept before the first word >= PAD_BEFORE (0.10 s) where the pause allows
    pause too short for both       -> single cut at the minimum-energy point of the pause

All functions work on a float array `x` that starts at absolute stream sample `off`; times are seconds on
the stream timeline, results are absolute sample indices.
"""
import numpy as np

FRAME = 0.010
PAD_AFTER = 0.15
PAD_BEFORE = 0.10
LONG_GAP = 1.0            # longer pauses are not kept whole: tail and lead are capped
GAP_TOL = 8               # frames (80 ms) of silence tolerated inside one stretch of speech (plosive closures)
TAIL_MAX = 0.45
HEAD_MAX = 0.40
MIN_THR = 10 ** (-50 / 20)  # never treat anything below -50 dBFS as speech


def frame_rms(x, sr, frame=FRAME):
    fl = int(sr * frame)
    n = len(x) // fl
    if n == 0:
        return np.zeros(0)
    return np.sqrt(np.mean(x[:n * fl].astype("float64").reshape(n, fl) ** 2, axis=1))


def speech_threshold(x, sr):
    """RMS level above which a 10 ms frame counts as speech: ~10 dB over the room tone, but always well
    below the loud parts of the recording."""
    fr = frame_rms(x, sr)
    if len(fr) == 0:
        return MIN_THR
    floor = float(np.percentile(fr, 10))
    loud = float(np.percentile(fr, 95))
    return float(max(MIN_THR, min(3.0 * floor, 0.1 * loud)))


def sliding_rms(x, sr, win=FRAME):
    """RMS over a centred 10 ms window for every sample."""
    w = max(2, int(sr * win))
    c = np.concatenate([[0.0], np.cumsum(x.astype("float64") ** 2)])
    idx = np.arange(len(x))
    lo = np.clip(idx - w // 2, 0, len(x))
    hi = np.clip(idx + w // 2, 0, len(x))
    return np.sqrt((c[hi] - c[lo]) / np.maximum(hi - lo, 1))


def _refine_end(v, a_f, limit_f):
    """Frame index (exclusive) where the speech that ends near frame a_f really stops."""
    lo, hi = max(0, a_f - 5), min(len(v) - 1, a_f + 3)
    idx = [f for f in range(lo, hi + 1) if v[f]]
    if not idx:
        return a_f
    last = idx[-1]
    k = last + 1
    limit_f = min(max(limit_f, last + 1), len(v))
    while k < limit_f and k - last <= GAP_TOL:
        if v[k]:
            last = k
        k += 1
    return last + 1


def _refine_start(v, b_f, floor_f):
    """Frame index where the speech that starts near frame b_f really begins."""
    lo, hi = max(0, b_f - 4), min(len(v) - 1, b_f + 2)
    idx = [f for f in range(lo, hi + 1) if v[f]]
    if not idx:
        return b_f
    first = idx[0]
    k = first - 1
    while k >= floor_f and first - k <= GAP_TOL:
        if v[k]:
            first = k
        k -= 1
    return first


def _argmin_time(env, sr, off, t0, t1, target):
    """Time (s, stream timeline) of the quietest point in [t0, t1]; near-ties (within 3 dB) go to the point
    closest to `target`."""
    i0 = int(round(t0 * sr)) - off
    i1 = int(round(t1 * sr)) - off
    i0, i1 = max(0, min(i0, len(env) - 1)), max(0, min(i1, len(env) - 1))
    if i1 < i0:
        i0, i1 = i1, i0
    seg = env[i0:i1 + 1:max(1, sr // 1000)]          # 1 ms grid
    pos = np.arange(i0, i1 + 1, max(1, sr // 1000))[:len(seg)]
    db = 20 * np.log10(seg + 1e-7)
    cost = np.round(db / 3.0) * 1e6 + np.abs((pos + off) / sr - target) * 1e3
    return (pos[int(np.argmin(cost))] + off) / sr


def _to_sample(t, sr, off, n):
    return int(min(max(round(t * sr), off), off + n))


def cut_between(x, sr, off, a, b):
    """Cut between the last word of line N (ends at ~a) and the first word of line N+1 (starts at ~b).
    Returns (end_of_N, start_of_N1) as absolute sample indices (equal unless the pause is long)."""
    thr = speech_threshold(x, sr)
    v = frame_rms(x, sr) > thr
    ff = lambda t: int(round((t - off / sr) / FRAME))
    tt = lambda f: off / sr + f * FRAME
    b = max(b, a)                                     # word times may overlap slightly
    ae = tt(_refine_end(v, ff(a), ff(b)))
    bs = tt(_refine_start(v, ff(b), ff(ae)))
    env = sliding_rms(x, sr)
    g = bs - ae
    if g > LONG_GAP:
        e = _argmin_time(env, sr, off, ae + PAD_AFTER, ae + TAIL_MAX, ae + 0.3)
        s = _argmin_time(env, sr, off, bs - HEAD_MAX, bs - PAD_BEFORE - 0.02, bs - 0.25)
    else:
        if g >= PAD_AFTER + PAD_BEFORE:
            t0, t1 = ae + PAD_AFTER, bs - PAD_BEFORE
        else:
            t0, t1 = min(ae, bs), max(ae, bs)
        e = s = _argmin_time(env, sr, off, t0, t1, ae + min(0.30, max(g, 0) / 2))
    n = len(x)
    return _to_sample(e, sr, off, n), _to_sample(s, sr, off, n)


def tail_end(x, sr, off, a):
    """End of a line that is NOT followed by another one (last line, stop, stall): keep ~0.2-0.45 s of
    room tone after the last word, at the quietest point, never beyond the audio we have."""
    thr = speech_threshold(x, sr)
    v = frame_rms(x, sr) > thr
    ff = lambda t: int(round((t - off / sr) / FRAME))
    ae = off / sr + _refine_end(v, ff(a), ff(a + 0.3)) * FRAME
    avail = (off + len(x)) / sr
    t1 = min(ae + TAIL_MAX, avail)
    if t1 <= ae + PAD_AFTER:
        return _to_sample(avail, sr, off, len(x))
    e = _argmin_time(sliding_rms(x, sr), sr, off, ae + PAD_AFTER, t1, ae + 0.3)
    return _to_sample(e, sr, off, len(x))


def head_start(x, sr, off, b, floor):
    """Start of a line whose first word starts at ~b: about 0.12-0.35 s of lead-in, at the quietest point,
    never before sample `floor`."""
    thr = speech_threshold(x, sr)
    v = frame_rms(x, sr) > thr
    ff = lambda t: int(round((t - off / sr) / FRAME))
    fl = max(0, ff(floor / sr))
    bs = off / sr + _refine_start(v, ff(b), fl) * FRAME
    t0 = max(bs - HEAD_MAX + 0.05, floor / sr)
    t1 = max(bs - PAD_BEFORE - 0.02, t0)
    if bs <= floor / sr + 0.02:
        return _to_sample(floor / sr, sr, off, len(x))
    s = _argmin_time(sliding_rms(x, sr), sr, off, t0, t1, bs - 0.2)
    return max(_to_sample(s, sr, off, len(x)), int(floor))


def tail_is_quiet(y, sr, secs=0.15, margin_db=22.0):
    """Same test the downstream tool uses to spot a cut-off recording: the last 0.15 s must be at least
    22 dB below the loudest frame."""
    fr = frame_rms(y, sr)
    k = int(secs / FRAME)
    if len(fr) <= k:
        return True
    db = 20 * np.log10(fr + 1e-9)
    return bool(db[-k:].max() <= db.max() - margin_db)
