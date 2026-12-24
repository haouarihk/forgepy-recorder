"""Audio capture, lossless WAV writing, sessions and manifest.

The raw mic stream is written untouched (no processing, no AGC) to WAV by a
dedicated writer thread. The STT gets a *copy* of each block through a bounded
queue (dropped, never blocking, if STT falls behind).
"""
import json
import queue
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
import soundfile as sf

SAMPLE_RATE = 48000
FORMATS = {"24-bit PCM": "PCM_24", "32-bit float": "FLOAT"}
GAP_SECONDS = 0.5


def list_input_devices():
    """[(index, label)] of input-capable devices."""
    import sounddevice as sd
    apis = sd.query_hostapis()
    out = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            out.append((i, f'{d["name"]}  [{apis[d["hostapi"]]["name"]}]'))
    return out


class WavWriter:
    """Writes blocks from a queue on its own thread; never drops audio."""

    def __init__(self, path, samplerate=SAMPLE_RATE, subtype="PCM_24"):
        self.path = Path(path)
        self.q: queue.Queue = queue.Queue()
        self.frames = 0
        self.peak = 0.0
        self.error = None
        self._f = sf.SoundFile(str(self.path), "w", samplerate=samplerate,
                               channels=1, subtype=subtype, format="WAV")
        self._t = threading.Thread(target=self._run, daemon=True, name="wav-writer")
        self._t.start()

    def write(self, block):
        self.q.put(block)

    def _run(self):
        try:
            while True:
                b = self.q.get()
                if b is None:
                    break
                self._f.write(b)
                self.frames += len(b)
                if len(b):
                    self.peak = max(self.peak, float(np.max(np.abs(b))))
        except Exception as e:  # disk full etc.
            self.error = e
        finally:
            self._f.close()

    def close(self):
        self.q.put(None)
        self._t.join()
        return self.frames, self.peak


class MicStream:
    """Always-open input stream (meter always live). Recording toggles a writer."""

    def __init__(self, samplerate=SAMPLE_RATE):
        self.samplerate = samplerate
        self.stream = None
        self.device = None
        self.n_channels = 1
        self.writer: WavWriter | None = None
        self.stt_q: queue.Queue | None = None
        self.peak = 0.0           # peak of most recent block (0..1)
        self.rms = 0.0
        self.last_block_time = 0.0
        self.overflows = 0
        self.env = []             # (min,max) per block while recording
        self._lock = threading.Lock()
        # continuous-stream mode: raw samples are also kept in memory so they can be cut into lines afterwards
        self.streaming = False
        self.n_samples = 0        # samples received since start_stream
        self._chunks: list[tuple[int, np.ndarray]] = []

    def open(self, device_index):
        import sounddevice as sd
        self.close()
        info = sd.query_devices(device_index)
        errs = []
        for ch in (1, min(2, max(1, info["max_input_channels"]))):
            try:
                st = sd.InputStream(device=device_index, samplerate=self.samplerate,
                                    channels=ch, dtype="float32", callback=self._callback)
                st.start()
                self.stream, self.device, self.n_channels = st, device_index, ch
                return
            except Exception as e:
                errs.append(str(e))
        raise RuntimeError("; ".join(errs))

    def close(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
        self.stream = None

    def _callback(self, indata, frames, time_info, status):
        if status.input_overflow:
            self.overflows += 1
        self.process_block(indata[:, 0].copy())

    def process_block(self, mono):
        """Handle one mono float32 block (called from the audio callback)."""
        self.peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
        self.rms = float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.0
        self.last_block_time = time.monotonic()
        w = self.writer
        if w is not None:
            w.write(mono)  # the raw stream goes to disk
            self.env.append((float(mono.min()), float(mono.max())))
            q = self.stt_q
            if self.streaming:
                with self._lock:
                    self._chunks.append((self.n_samples, mono))
                    start = self.n_samples
                    self.n_samples += len(mono)
            if q is not None:
                try:
                    q.put_nowait((start, mono.copy()) if self.streaming else mono.copy())  # STT gets its own copy
                except queue.Full:
                    pass  # STT behind: drop for STT only, never for the WAV

    def start_recording(self, path, subtype="PCM_24", stt_q=None):
        with self._lock:
            self.env = []
            self.overflows = 0
            self.writer = WavWriter(path, self.samplerate, subtype)
            self.stt_q = stt_q

    def start_stream(self, raw_path, subtype="PCM_24", stt_q=None):
        """One continuous recording: raw samples go to `raw_path` (lossless backup) AND are kept in memory
        so the app can cut them into per-line attempts. Sample 0 = first block after this call."""
        with self._lock:
            self._chunks, self.n_samples = [], 0
        self.streaming = True
        self.start_recording(raw_path, subtype, stt_q)

    def stop_stream(self):
        """Stop writing; the in-memory samples stay available until release_stream()."""
        self.streaming = False
        return self.stop_recording()

    def release_stream(self):
        with self._lock:
            self._chunks, self.n_samples = [], 0

    def get_samples(self, s0, s1):
        """Exact samples [s0, s1) of the stream (clamped to what is available)."""
        with self._lock:
            chunks = list(self._chunks)
        parts = []
        for st, c in chunks:
            if st + len(c) <= s0 or st >= s1:
                continue
            parts.append(c[max(0, s0 - st):max(0, s1 - st)])
        return np.concatenate(parts) if parts else np.zeros(0, "float32")

    def first_available(self):
        with self._lock:
            return self._chunks[0][0] if self._chunks else self.n_samples

    def trim_before(self, s):
        """Forget whole chunks that end before sample s (memory only; the raw file keeps everything)."""
        with self._lock:
            while self._chunks and self._chunks[0][0] + len(self._chunks[0][1]) <= s:
                self._chunks.pop(0)

    def stop_recording(self):
        with self._lock:
            w, self.writer, self.stt_q = self.writer, None, None
        return w.close() if w else (0, 0.0)


def db(x: float) -> float:
    return 20 * np.log10(max(x, 1e-6))


def envelope(data: np.ndarray, buckets: int):
    """(min,max) pairs, ~buckets long, for waveform drawing."""
    n = len(data)
    if n == 0:
        return []
    buckets = max(1, min(buckets, n))
    edges = np.linspace(0, n, buckets + 1, dtype=int)
    return [(float(data[a:b].min()), float(data[a:b].max())) for a, b in zip(edges[:-1], edges[1:]) if b > a]


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", s).strip("-")[:60] or "script"


_SAVER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="save")   # the folder may be on a slow share
_PENDING = {}                                                             # path -> write still in progress


def wait_written(path):
    f = _PENDING.pop(str(path), None)
    if f:
        f.result()


class Session:
    """A recording session folder + manifest.json."""

    def __init__(self, base: Path, script_name: str, takes: list[str], subtype="PCM_24"):
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir = Path(base) / f"{safe_name(script_name)}-{stamp}"
        self.dir.mkdir(parents=True, exist_ok=False)
        self.script_name = script_name
        self.subtype = subtype
        self.created = datetime.now().isoformat(timespec="seconds")
        self.takes = [{"index": i + 1, "text": t, "selected": None, "attempts": []}
                      for i, t in enumerate(takes)]
        self.combined = None
        self.save()

    @classmethod
    def resume(cls, base: Path, script_name: str, takes: list[str]):
        """Reopen the newest session of this script if its lines are unchanged, else None."""
        pat = re.compile(re.escape(safe_name(script_name)) + r"-\d{8}-\d{6}")
        dirs = sorted(d for d in Path(base).glob("*") if pat.fullmatch(d.name) and (d / "manifest.json").exists())
        if not dirs:
            return None
        m = json.loads((dirs[-1] / "manifest.json").read_text())
        if [t["text"] for t in m["takes"]] != list(takes):
            return cls._carry_over(base, script_name, takes, dirs[-1], m)
        s = cls.__new__(cls)
        s.dir, s.script_name, s.takes = dirs[-1], script_name, m["takes"]
        s.subtype, s.created, s.combined = m["subtype"], m["created"], m.get("combined")
        return s

    @classmethod
    def _carry_over(cls, base, script_name, takes, old_dir, m):
        """Script was edited: new session that keeps the recordings of every unchanged line."""
        old = {t["text"]: t for t in m["takes"] if t["attempts"]}
        if not any(t in old for t in takes):
            return None
        s = cls(base, script_name, takes, m["subtype"])
        for i, text in enumerate(takes):
            o = old.get(text)
            if not o:
                continue
            for a in o["attempts"]:
                wait_written(old_dir / a["file"])
                p = s.next_attempt_path(i)
                shutil.copy2(old_dir / a["file"], p)
                s.takes[i]["attempts"].append({**a, "file": p.name})
            s.takes[i]["selected"] = o["selected"]
        s.save()
        return s

    def next_attempt_path(self, i: int) -> Path:
        n = len(self.takes[i]["attempts"]) + 1
        return self.dir / f"take_{i + 1:03d}_a{n:02d}.wav"

    def commit(self, i: int, path: Path, frames: int, peak: float, select=True):
        t = self.takes[i]
        t["attempts"].append({
            "file": Path(path).name, "frames": frames,
            "duration_s": round(frames / SAMPLE_RATE, 3),
            "peak_dbfs": round(float(db(peak)), 2),
            "recorded": datetime.now().isoformat(timespec="seconds")})
        if select:
            t["selected"] = len(t["attempts"]) - 1
        self.save()

    def add_attempt(self, i: int, samples: np.ndarray):
        """Write already-cut samples as the next attempt of take i (exact slice, no processing)."""
        p = self.next_attempt_path(i)
        _PENDING[str(p)] = _SAVER.submit(sf.write, str(p), samples.copy(), SAMPLE_RATE,
                                         subtype=self.subtype, format="WAV")
        peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
        self.commit(i, p, len(samples), peak)
        return p, peak

    def select(self, i: int, attempt: int):
        self.takes[i]["selected"] = attempt
        self.save()

    def selected_file(self, i: int):
        t = self.takes[i]
        if t["selected"] is None:
            return None
        p = self.dir / t["attempts"][t["selected"]]["file"]
        wait_written(p)
        return p

    def export_combined(self, gap=GAP_SECONDS):
        """Concatenate the selected attempt of every recorded take."""
        out = self.dir / "combined.wav"
        gap_arr = np.zeros(int(gap * SAMPLE_RATE), dtype="float32")
        total, parts = 0, []
        with sf.SoundFile(str(out), "w", samplerate=SAMPLE_RATE, channels=1,
                          subtype=self.subtype, format="WAV") as f:
            for i in range(len(self.takes)):
                p = self.selected_file(i)
                if p is None or not p.exists():
                    continue
                if total:
                    f.write(gap_arr)
                    total += len(gap_arr)
                data, sr = sf.read(str(p), dtype="float32")
                f.write(data)
                parts.append({"take": i + 1, "start_s": round(total / SAMPLE_RATE, 3)})
                total += len(data)
        self.combined = {"file": out.name, "duration_s": round(total / SAMPLE_RATE, 3),
                         "gap_s": gap, "takes": parts}
        self.save()
        return out

    def save(self):
        m = {"script": self.script_name, "created": self.created,
             "sample_rate": SAMPLE_RATE, "channels": 1, "subtype": self.subtype,
             "takes": self.takes, "combined": self.combined}
        tmp = self.dir / "manifest.json.tmp"
        tmp.write_text(json.dumps(m, indent=2, ensure_ascii=False))
        tmp.replace(self.dir / "manifest.json")
