"""Trim key/mouse-click noise and dead air from a take (edges only; speech is never touched)."""
import numpy as np

HOP = 0.005


def _env_db(x, sr):
    n = int(HOP * sr)
    k = len(x) // n
    r = np.sqrt((x[:k * n].reshape(k, n) ** 2).mean(1) + 1e-12)
    return 20 * np.log10(r)


def _runs(mask):
    out, i = [], 0
    while i < len(mask):
        if mask[i]:
            j = i
            while j < len(mask) and mask[j]:
                j += 1
            out.append([i, j])
            i = j
        else:
            i += 1
    return out


def find_speech(x, sr, rise_db=12, noise_drop_db=10):
    db = _env_db(x, sr)
    floor = np.percentile(db, 10)
    merged = []
    for a, b in _runs(db > floor + rise_db):
        if merged and (a - merged[-1][1]) * HOP < 0.12:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    segs = [(a * HOP, b * HOP, float(db[a:b].max())) for a, b in merged]
    if not segs:
        return [], []
    main = max(s[2] for s in segs)
    keep, noise = [], []
    for s in segs:
        (noise if ((s[1] - s[0]) < 0.30 and s[2] < main - noise_drop_db) else keep).append(s)
    return keep, noise


def _refine(db, t0, t1, words, peak):
    """Move the speech start/end inward to the real onset/offset near the recogniser's first/last word,
    but only across stretches that contain no sustained speech-level sound."""
    w0, w1 = words
    thr, need = peak - 16, int(0.08 / HOP)
    def sustained(i):
        return db[i] > thr and np.mean(db[i:i + need]) > thr - 4
    def quiet(a, b):            # no run >= 100 ms above thr inside [a, b) seconds
        seg = db[int(a / HOP):int(b / HOP)] > thr
        return all((r[1] - r[0]) * HOP < 0.10 for r in _runs(seg))
    n0, n1, why = t0, t1, []
    if w0 - t0 > 0.25:
        lo, hi = int(max(t0, w0 - 0.35) / HOP), int((w0 + 0.25) / HOP)
        for i in range(lo, min(hi, len(db) - need)):
            if sustained(i):
                if i * HOP > t0 and quiet(t0, i * HOP):
                    n0 = i * HOP
                    why.append("start")
                break
    if t1 - w1 > 0.4:
        lo, hi = int((w1 - 0.25) / HOP), int(min(t1, w1 + 0.5) / HOP)
        for i in range(hi, lo, -1):
            if i + need < len(db) and sustained(i):
                e = (i + need) * HOP
                if e < t1 and quiet(e, t1):
                    n1 = e
                    why.append("end")
                break
    return n0, n1, why


def clean(x, sr, lead=0.15, tail=0.35, rise_db=12, noise_drop_db=10, words=None):
    keep, noise = find_speech(x, sr, rise_db, noise_drop_db)
    if words and noise:
        # a short, quiet burst the recogniser actually heard as a word (often a soft last word such as "six")
        # is speech, not a click
        w0, w1 = words
        rescued = [n for n in noise if n[1] > w0 - 0.05 and n[0] < w1 + 0.10]
        if rescued:
            keep = sorted(keep + rescued)
            noise = [n for n in noise if n not in rescued]
    if not keep:
        return None, {"status": "no speech found"}
    t0, t1 = keep[0][0], keep[-1][1]
    refined = []
    if words:
        db = _env_db(x, sr)
        t0, t1, refined = _refine(db, t0, t1, words, max(s[2] for s in keep))
    start, end = t0 - lead, t1 + tail
    for s in noise:
        if s[1] <= t0:
            start = max(start, (s[1] + t0) / 2)
        if s[0] >= t1:
            end = min(end, (t1 + s[0]) / 2)
    start, end = max(0, start), min(len(x) / sr, end)
    y = x[int(start * sr):int(end * sr)].copy()
    fi, fo = int(0.008 * sr), int(0.04 * sr)
    y[:fi] *= np.linspace(0, 1, fi)
    y[-fo:] *= np.linspace(1, 0, fo)
    sp = y[int((t0 - start) * sr):int((t1 - start) * sr)]
    return y, {"status": "ok", "lead": t0 - start, "span": t1 - t0,
               "rms_db": float(20 * np.log10(np.sqrt(np.mean(sp ** 2)) + 1e-12)),
               "edge_cuts": sum(1 for s in noise if s[1] <= t0 or s[0] >= t1),
               "left_inside": sum(1 for s in noise if t0 < s[0] and s[1] < t1),
               "refined": refined}
