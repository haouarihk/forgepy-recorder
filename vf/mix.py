"""Stage 5: place sound effects (design times -> real times) under the narration."""
import json
import os
import subprocess

import numpy as np
import soundfile as sf

SR = 48000


def _load(packs, name):
    pack, base = name.split("/")
    path = os.path.join(packs, pack, "Audio", base + ".ogg")
    if not os.path.isfile(path):
        raise SystemExit(f"missing sound effect: {path}")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def run(ch, warp, new_dur, mod, log):
    a = ch.cfg["audio"]
    n = int(new_dur * SR)
    buf = np.zeros((n, 2), dtype=np.float32)
    cache, evs = {}, (mod.events() if hasattr(mod, "events") else [])
    for t, name, db in evs:
        clip = cache.setdefault(name, _load(a["sfx_dir"], name)) * 10 ** ((db + a["sfx_trim_db"]) / 20)
        i = int(warp.new(t) * SR)
        j = min(n, i + len(clip))
        if i < n:
            buf[i:j] += clip[:j - i]
    voice, vsr = sf.read(ch.p("narration.wav"), dtype="float32")
    assert vsr == SR, "narration must be 48 kHz"
    m = min(n, len(voice))
    buf[:m] += voice[:m, None]
    peak = float(np.abs(buf).max())
    if peak > 0.89:
        buf *= 0.89 / peak
    f = int(0.01 * SR)
    buf[-f:] *= np.linspace(1, 0, f)[:, None]
    sf.write(ch.p("final_audio.wav"), buf, SR, subtype="PCM_24")
    log(f"mixed {len(evs)} sound effects under the narration (peak {20 * np.log10(max(peak, 1e-9)):.1f} dBFS)")
