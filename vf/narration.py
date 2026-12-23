"""Stage 3: place cleaned takes on the timeline, even out levels, gate + compress + loudness-normalise."""
import json
import subprocess

import numpy as np
import soundfile as sf

STEREO_OFFSET_DB = 3.0   # mono narration played on 2 speakers measures +3 LU in the final video


def chain(a):
    g, c = a["gate"], a["compressor"]
    return (f"highpass=f={a['highpass']},"
            f"agate=threshold={g['threshold']}:ratio={g['ratio']}:range={g['range']}:attack={g['attack']}:release={g['release']},"
            f"acompressor=threshold={c['threshold']}:ratio={c['ratio']}:attack={c['attack']}:release={c['release']}:makeup={c['makeup']}")


def run(ch, log):
    T, tl = json.load(open(ch.p("takes.json"))), json.load(open(ch.p("timeline.json")))
    a = ch.cfg["audio"]
    SR = next(iter(T.values()))["sr"]
    med = float(np.median([v["rms_db"] for v in T.values()]))
    lim = ch.cfg["narration"]["max_level_adjust_db"]
    buf = np.zeros(int((tl["new_dur"] + 1) * SR))
    for k, v in T.items():
        g = float(np.clip(med - v["rms_db"], -lim, lim))
        y, _ = sf.read(ch.p("cleaned", f"take_{int(k):03d}.wav"), dtype="float64")
        start = int((tl["takes"][k]["start"] - v["lead"]) * SR)
        buf[start:start + len(y)] += y * 10 ** (g / 20)
    tmp, final = ch.p("_narr_tmp.wav"), ch.p("narration.wav")
    sf.write(tmp, buf, SR, subtype="PCM_24")
    target = a["video_lufs"] - STEREO_OFFSET_DB
    pre, tp = chain(a), a["true_peak"]
    m = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", tmp, "-af",
                        f"{pre},loudnorm=I={target}:TP={tp}:LRA=9:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True).stderr
    ms = json.loads(m[m.rindex("{"):m.rindex("}") + 1])
    flt = (f"{pre},loudnorm=I={target}:TP={tp}:LRA=9:measured_I={ms['input_i']}:measured_TP={ms['input_tp']}"
           f":measured_LRA={ms['input_lra']}:measured_thresh={ms['input_thresh']}:offset={ms['target_offset']}:linear=true")
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", tmp, "-af", flt,
                    "-ar", str(SR), "-c:a", "pcm_s24le", final], check=True)
    import os
    os.remove(tmp)
    log(f"narration built: raw {float(ms['input_i']):.1f} LUFS -> {target:.1f} LUFS mono (video {a['video_lufs']:.1f})")
