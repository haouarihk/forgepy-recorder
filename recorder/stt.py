"""Offline streaming STT (Vosk, small English model) on its own thread."""
import queue
import threading
from fractions import Fraction
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

MODEL_ROOT = Path(__file__).parent / "models" / "vosk-small-en-us-0.15"


def find_model():
    """Return the model dir (contains 'am' and 'conf'), or None."""
    if not MODEL_ROOT.exists():
        return None
    for p in [MODEL_ROOT, *MODEL_ROOT.iterdir()]:
        if p.is_dir() and (p / "am").exists() and (p / "conf").exists():
            return p
    return None


class SttWorker(threading.Thread):
    """Consumes float32 mono blocks from in_q, emits to out_q:
    ('status', 'loading'|'ready'|'error: ...'), ('partial', text), ('final', text)."""

    def __init__(self, samplerate=48000, model_path=None):
        super().__init__(daemon=True, name="stt")
        self.in_q: queue.Queue = queue.Queue(maxsize=300)  # ~ 30 s of 100 ms blocks
        self.out_q: queue.Queue = queue.Queue()
        self.samplerate = samplerate
        self.model_path = model_path or find_model()
        self.ready = threading.Event()
        self._halt = threading.Event()
        frac = Fraction(16000, samplerate)
        self._up, self._down = frac.numerator, frac.denominator

    def stop(self):
        self._halt.set()
        self.in_q.put(None)

    def run(self):
        try:
            import vosk
            vosk.SetLogLevel(-1)
            if self.model_path is None:
                raise FileNotFoundError("model not found in models/vosk-small-en-us-0.15")
            self.out_q.put(("status", "loading"))
            model = vosk.Model(str(self.model_path))
            rec = vosk.KaldiRecognizer(model, 16000)
            rec.SetWords(True)           # word timestamps (stream time) for cutting continuous recordings
            rec.SetPartialWords(True)
            self.ready.set()
            self.out_q.put(("status", "ready"))
        except Exception as e:
            self.out_q.put(("status", f"error: {e}"))
            return
        import json
        fed = 0          # samples (at self.samplerate) given to the recognizer since the last reset
        carry = np.zeros(0, "float32")

        def words_of(lst):
            return [(w["word"], w["start"], w["end"]) for w in lst or []]

        while not self._halt.is_set():
            b = self.in_q.get()
            if b is None:
                if self._halt.is_set():
                    break
                continue
            if isinstance(b, str):           # control message
                if b == "flush":
                    res = json.loads(rec.FinalResult())
                    self.out_q.put(("words", words_of(res.get("result")), True))
                    self.out_q.put(("final", res.get("text", "")))
                    self.out_q.put(("flushed", ""))
                elif b == "reset":
                    rec = vosk.KaldiRecognizer(model, 16000)   # Reset() would keep the old time base
                    rec.SetWords(True)
                    rec.SetPartialWords(True)
                    fed, carry = 0, np.zeros(0, "float32")
                    self.out_q.put(("reset", ""))          # everything before this marker is stale
                continue
            if isinstance(b, tuple):         # (start_sample, block): keep the stream timeline exact
                start, b = b
                if start > fed + len(carry):           # blocks were dropped upstream: fill with silence
                    b = np.concatenate([np.zeros(start - fed - len(carry), "float32"), b])
            # whole multiples of the decimation factor only, so stream time never drifts
            buf = np.concatenate([carry, b]) if len(carry) else b
            n = len(buf) - len(buf) % self._down
            carry = buf[n:]
            if n == 0:
                continue
            blk = buf[:n]
            fed += n
            x = resample_poly(blk, self._up, self._down) if self._down != 1 or self._up != 1 else blk
            pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
            if rec.AcceptWaveform(pcm):
                res = json.loads(rec.Result())
                self.out_q.put(("words", words_of(res.get("result")), True))
                self.out_q.put(("final", res.get("text", "")))
            else:
                res = json.loads(rec.PartialResult())
                self.out_q.put(("words", words_of(res.get("partial_result")), False))
                self.out_q.put(("partial", res.get("partial", "")))
