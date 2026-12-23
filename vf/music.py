"""Lay one continuous music bed under a finished (joined) video.
The track is looped with a crossfade if shorter than the video, set to a fixed loudness, ducked a little
under the voice, faded in/out, and mixed in without changing the video stream."""
import os
import re
import subprocess
import tempfile

import numpy as np

SR = 48000


def _read(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype="<f4").reshape(-1, 2).astype("float64")


def _duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def loudness(path, extra=""):
    """(integrated LUFS, true peak dBTP) of an audio/video file"""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=true" + extra,
                        "-f", "null", "-"], capture_output=True, text=True)
    tail = r.stderr.split("Summary:")[-1]
    i = float(re.search(r"\bI:\s+(-?[\d.]+)\s+LUFS", tail).group(1))
    p = float(re.search(r"Peak:\s+(-?[\d.]+)\s+dBFS", tail).group(1))
    return i, p


def _looped(x, need, xfade=4.0):
    """repeat x with an equal-power crossfade at each seam until it covers `need` seconds"""
    n, k = need * SR, int(xfade * SR)
    out = x.copy()
    t = np.linspace(0, np.pi / 2, k)[:, None]
    while len(out) < n + k:
        out = np.concatenate([out[:-k], out[-k:] * np.cos(t) + x[:k] * np.sin(t), x[k:]])
    return out[: int(n)]


def _duck_curve(voice, dur_n, duck_db, hold=0.45, ramp=0.35):
    """per-sample gain (linear) that dips by duck_db while there is speech, with smooth ramps"""
    blk = int(0.05 * SR)
    nb = len(voice) // blk
    rms = np.sqrt((voice[: nb * blk].reshape(nb, blk) ** 2).mean(1)) + 1e-9
    db = 20 * np.log10(rms)
    active = (db > np.percentile(db, 95) - 28).astype("float64")        # speech, not room noise
    h = int(hold / 0.05)
    active = (np.convolve(active, np.ones(2 * h + 1), "same") > 0).astype("float64")
    k = max(3, int(ramp / 0.05))
    active = np.convolve(active, np.hanning(k) / np.hanning(k).sum(), "same")
    g = 10 ** (-duck_db * active / 20)
    out = np.repeat(g, blk)
    return np.concatenate([out, np.full(max(0, dur_n - len(out)), g[-1] if len(g) else 1.0)])[:dur_n]


def add_music(video, music, out, music_lufs=-34.0, duck_db=4.0, fade_in=2.0, fade_out=3.5, log=print):
    """music_lufs = loudness of the music bed as it sits in the mix (after ducking, fades)."""
    dur = _duration(video)
    bed = _looped(_read(music), dur)
    voice = _read(video).mean(1)
    n = len(bed)
    bed *= _duck_curve(voice, n, duck_db)[:, None]
    n_fi, n_fo = int(fade_in * SR), int(fade_out * SR)
    bed[:n_fi] *= np.linspace(0, 1, n_fi)[:, None] ** 2
    bed[-n_fo:] *= np.linspace(1, 0, n_fo)[:, None] ** 2
    with tempfile.TemporaryDirectory() as td:
        raw, wav = os.path.join(td, "bed.f32"), os.path.join(td, "bed.wav")
        bed.astype("<f4").tofile(raw)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", raw,
                        "-c:a", "pcm_f32le", wav], check=True)
        i0, _ = loudness(wav)
        gain = music_lufs - i0
        fc = (f"[1:a]volume={gain}dB,aformat=channel_layouts=stereo[m];"
              f"[0:a]aformat=channel_layouts=stereo[v];[v][m]amix=inputs=2:normalize=0:duration=first[a]")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", video, "-i", wav, "-filter_complex", fc,
                        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                        "-movflags", "+faststart", out], check=True)
    i, p = loudness(out)
    log(f"music bed set to {music_lufs:.0f} LUFS after {duck_db:.0f} dB ducking (gain {gain:+.1f} dB on the track); "
        f"video now {i:.1f} LUFS, true peak {p:.1f} dBTP")
    return i, p
