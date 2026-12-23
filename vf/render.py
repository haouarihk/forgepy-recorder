"""Stage 4: render the scenes module to a silent 1080p video along the warped timeline."""
import json
import os
import subprocess
import multiprocessing

import cairo

_S = {}


def _setup(ch, warp):
    mod = ch.load_scenes()
    if hasattr(mod, "on_warp"):
        mod.on_warp(warp)
    _S.update(mod=mod, warp=warp)


def frame(t):
    mod, warp = _S["mod"], _S["warp"]
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, mod.W, mod.H)
    ctx = cairo.Context(s)
    ctx.set_antialias(cairo.ANTIALIAS_BEST)
    mod.render(ctx, warp.old(t), t)
    return s


def _bytes(i):
    return bytes(frame(i / _S["mod"].FPS).get_data())


def stills(ch, warp, times):
    _setup(ch, warp)
    os.makedirs(ch.p("stills"), exist_ok=True)
    out = []
    for t in times:
        p = ch.p("stills", f"t_{t:06.2f}.png")
        frame(t).write_to_png(p)
        out.append(p)
    return out


def video(ch, warp, new_dur, log, workers=7, out=None):
    _setup(ch, warp)
    mod, v = _S["mod"], ch.cfg["video"]
    fps = mod.FPS
    n = int(new_dur * fps)
    out = out or ch.p("silent.mp4")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr0",
           "-s", f"{mod.W}x{mod.H}", "-r", str(fps), "-i", "-", "-c:v", "libx264", "-preset", "medium",
           "-crf", str(v["crf"]), "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
           "-color_trc", "bt709", "-movflags", "+faststart", out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    with multiprocessing.get_context("fork").Pool(workers) as pool:   # 3.14 defaults to forkserver; workers need the scene state
        for k, b in enumerate(pool.imap(_bytes, range(n), chunksize=4)):
            p.stdin.write(b)
            if k and k % 1200 == 0:
                log(f"  rendered {k}/{n} frames")
    p.stdin.close()
    p.wait()
    log(f"video rendered: {n} frames @ {fps} fps")
