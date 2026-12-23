"""Stage 2: place takes on the real timeline and derive the design->real time map from `events`."""
import json
import re

from . import timewarp

_AT = re.compile(r'^take\s+(\d+)(?:\s+(start|end))?(?:\s+"([^"]+)")?(?:\s+([+-]\d+(?:\.\d+)?))?$')


def parse_at(expr, S, E, texts, spans):
    expr = expr.strip()
    if expr.startswith("abs "):
        return float(expr[4:])
    m = _AT.match(expr)
    if not m:
        raise SystemExit(f"bad time expression {expr!r}  (use: abs 3.3 | take N [start|end] [\"phrase\"] [+off])")
    n, which, phrase, off = int(m[1]), m[2] or "start", m[3], float(m[4] or 0)
    if phrase:
        f = texts[n].find(phrase)
        if f < 0:
            raise SystemExit(f"phrase {phrase!r} not found in take {n}: {texts[n]!r}")
        return S[n] + f / max(1, len(texts[n])) * spans[n] + off
    return (E if which == "end" else S)[n] + off


def run(ch, design_dur, log):
    T = json.load(open(ch.p("takes.json")))
    N = sorted(int(k) for k in T)
    texts = {n: T[str(n)]["text"] for n in N}
    spans = {n: T[str(n)]["span"] for n in N}
    c = ch.cfg["narration"]
    gaps = {int(k): v for k, v in c["gaps"].items()}
    starts = {int(k): v for k, v in c["starts"].items()}
    S, E = {}, {}
    for n in N:
        if n == N[0]:
            S[n] = starts.get(n) and parse_at(starts[n], S, E, texts, spans) or c["first_start"]
        else:
            s = E[n - 1] + gaps.get(n - 1, c["default_gap"])
            if n in starts:
                s = max(parse_at(starts[n], S, E, texts, spans), E[n - 1] + c["min_gap"])
            S[n] = s
        E[n] = S[n] + spans[n]
    anchors, prev_end, notes = [(0.0, 0.0)], 0.0, []
    for ev in sorted(ch.cfg["events"], key=lambda e: e["design"]):
        o, ln = ev["design"], ev.get("len", 0.5)
        want = parse_at(ev["at"], S, E, texts, spans)
        nw = max(want, prev_end + 0.02)
        if nw - want > 0.05:
            notes.append(f"event @design {o:.1f}s lands {nw - want:.2f}s after its word ({ev['at']})")
        if o > anchors[-1][0]:
            anchors.append((o, nw))
        anchors.append((o + ln, nw + ln))
        prev_end = nw + ln
    anchors = sorted(set(anchors))
    new_dur = anchors[-1][1] + (design_dur - anchors[-1][0])
    tail = ch.cfg["narration"].get("tail_after_last", 0.0)
    new_dur = max(new_dur, E[N[-1]] + 1.0 + tail)
    warns = []
    for (o0, n0), (o1, n1) in zip(anchors, anchors[1:]):
        sl = (n1 - n0) / (o1 - o0)
        if (o1 - o0) > 0.6 and not 0.25 <= sl <= 3.0:
            warns.append(f"design {o0:.1f}-{o1:.1f}s plays at {sl:.2f}x (only matters if something scripted moves there)")
    json.dump(dict(anchors=anchors, new_dur=new_dur,
                   takes={n: dict(start=S[n], end=E[n]) for n in N}, notes=notes, warnings=warns),
              open(ch.p("timeline.json"), "w"), indent=1)
    for x in notes:
        log("note: " + x)
    log(f"timeline: {new_dur:.1f}s real vs {design_dur:.1f}s design, {len(anchors)} anchors")
    return timewarp.Warp(anchors), new_dur
