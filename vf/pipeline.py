"""Stage runner with content-hash caching + final QA report."""
import hashlib
import json
import os
import subprocess
import time

import numpy as np
import soundfile as sf

from . import align, mix, narration, pick, render
from .config import FORGE

STAGES = ["pick", "align", "narration", "render", "mix", "mux"]
HERE = os.path.join(FORGE, "vf")


def _h(*parts):
    m = hashlib.sha1()
    for p in parts:
        m.update(p if isinstance(p, bytes) else str(p).encode())
        m.update(b"\0")
    return m.hexdigest()[:16]


def _file(path):
    return open(path, "rb").read() if os.path.exists(path) else b""


def _code(*names):
    return b"".join(_file(os.path.join(HERE, n + ".py")) for n in names)


def _cfg(ch, *keys):
    return json.dumps({k: ch.cfg[k] for k in keys}, sort_keys=True)


def keys(ch):
    manifest = _file(os.path.join(ch.session_dir(), "manifest.json"))
    scenes = _file(ch.scenes_path)
    a = dict(ch.cfg["audio"])
    k = {}
    k["pick"] = _h(manifest, _cfg(ch, "pick", "clean"), _code("pick", "audio_clean", "stt"))
    k["align"] = _h(k["pick"], _cfg(ch, "narration", "events"), scenes, _code("align", "timewarp"))
    k["narration"] = _h(k["pick"], k["align"], _cfg(ch, "audio", "narration"), _code("narration"))
    k["render"] = _h(k["align"], scenes, _code("render", "draw", "timewarp"), _cfg(ch, "video"))
    k["mix"] = _h(k["narration"], k["align"], scenes, _cfg(ch, "audio"), _code("mix"))
    k["mux"] = _h(k["render"], k["mix"])
    return k


def _outputs(ch):
    return {"pick": "takes.json", "align": "timeline.json", "narration": "narration.wav", "render": "silent.mp4",
            "mix": "final_audio.wav", "mux": "chapter.mp4"}


def build(ch, force=None, from_stage=None, log=print):
    state_p = ch.p("state.json")
    state = json.load(open(state_p)) if os.path.exists(state_p) else {}
    k = keys(ch)
    stale = set()
    if from_stage:
        stale |= set(STAGES[STAGES.index(from_stage):])
    if force:
        stale |= set(force)
    ran = []
    warp = new_dur = mod = None

    def load_timeline():
        from .timewarp import Warp
        tl = json.load(open(ch.p("timeline.json")))
        return Warp(tl["anchors"]), tl["new_dur"]

    for st in STAGES:
        out = ch.p(_outputs(ch)[st])
        if st in stale or state.get(st) != k[st] or not os.path.exists(out):
            t0 = time.time()
            log(f"[{st}] running")
            if st == "pick":
                pick.run(ch, log)
            elif st == "align":
                mod = mod or ch.load_scenes()
                align.run(ch, mod.DESIGN_DUR, log)
            elif st == "narration":
                narration.run(ch, log)
            elif st == "render":
                warp, new_dur = load_timeline()
                render.video(ch, warp, new_dur, log)
            elif st == "mix":
                warp, new_dur = load_timeline()
                mod = ch.load_scenes()
                if hasattr(mod, "on_warp"):
                    mod.on_warp(warp)
                mix.run(ch, warp, new_dur, mod, log)
            elif st == "mux":
                subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", ch.p("silent.mp4"),
                                "-i", ch.p("final_audio.wav"), "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
                                "-shortest", out], check=True)
            state[st] = k[st]
            json.dump(state, open(state_p, "w"), indent=1)
            ran.append(st)
            log(f"[{st}] done in {time.time() - t0:.0f}s")
        else:
            log(f"[{st}] up to date (cached)")
    return ran


def _ebur(path):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    t = r[r.rindex("Summary:"):]
    return float(t.split("I:")[1].split("LUFS")[0]), float(t.split("Peak:")[-1].split("dBFS")[0])


def _dur(path):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                capture_output=True, text=True).stdout)


def verify(ch):
    """Machine checks + a short markdown report. Returns (ok, lines)."""
    mp4 = ch.p("chapter.mp4")
    tl = json.load(open(ch.p("timeline.json")))
    takes = json.load(open(ch.p("takes.json")))
    a = ch.cfg["audio"]
    lufs, tp = _ebur(mp4)
    vd, ad = _dur(ch.p("silent.mp4")), _dur(ch.p("final_audio.wav"))
    res = []

    def chk(name, ok, detail):
        res.append((("PASS" if ok else "FAIL"), name, detail))
    chk("loudness", abs(lufs - a["video_lufs"]) <= 1.0, f"{lufs:.1f} LUFS (target {a['video_lufs']:.1f} +-1)")
    chk("true peak", tp <= -1.0, f"{tp:.1f} dBTP (limit -1.0)")
    chk("a/v length", abs(vd - ad) <= 0.1, f"video {vd:.2f}s, audio {ad:.2f}s")
    from . import render as R
    from .timewarp import Warp
    pics = R.stills(ch, Warp(tl["anchors"]), [tl["new_dur"] * f for f in (0.15, 0.5, 0.9)])
    import cairo
    sd = []
    for p in pics:
        s = cairo.ImageSurface.create_from_png(p)
        arr = np.frombuffer(s.get_data(), dtype=np.uint8)
        sd.append(float(arr.std()))
    chk("frames not blank", min(sd) > 5, f"pixel std {', '.join(f'{x:.0f}' for x in sd)}")
    sw = [f"take {i} -> attempt {v['attempt']} ({v['why']})" for i, v in takes.items() if v["why"] != "tool selection"]
    warn = list(tl.get("notes", [])) + list(tl.get("warnings", []))
    lines = [f"# {ch.id} build report", ""] + [f"- {s}: {n} — {d}" for s, n, d in res]
    lines += ["", f"duration {tl['new_dur']:.1f}s, {len(takes)} takes"]
    if sw:
        lines += ["", "takes not using the tool's selection:"] + [f"- {x}" for x in sw]
    if warn:
        lines += ["", "timing notes:"] + [f"- {x}" for x in warn]
    open(ch.p("report.md"), "w").write("\n".join(lines) + "\n")
    return all(r[0] == "PASS" for r in res), lines
