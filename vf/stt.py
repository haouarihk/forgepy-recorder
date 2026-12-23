"""Tiny offline STT (Vosk) used for take scoring."""
import json
import os
import re

import numpy as np
import soundfile as sf

_model = {}


def model(recorder_dir):
    if "m" not in _model:
        from vosk import Model, SetLogLevel
        SetLogLevel(-1)
        for root, dirs, _ in os.walk(os.path.join(recorder_dir, "models")):
            if "am" in dirs:
                _model["m"] = Model(root)
                break
        else:
            raise RuntimeError("no vosk model found under recorder_dir/models")
    return _model["m"]


def transcribe(path, recorder_dir):
    from vosk import KaldiRecognizer
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(1)
    y = np.interp(np.arange(0, len(x), sr / 16000), np.arange(len(x)), x)
    pcm = (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()
    r = KaldiRecognizer(model(recorder_dir), 16000)
    for i in range(0, len(pcm), 8000):
        r.AcceptWaveform(pcm[i:i + 8000])
    return json.loads(r.FinalResult()).get("text", "")


def norm(s):
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("-", " ")).split()


def word_span(path, recorder_dir):
    """(first_word_start, last_word_end) in seconds according to the recogniser, or None."""
    from vosk import KaldiRecognizer
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(1)
    y = np.interp(np.arange(0, len(x), sr / 16000), np.arange(len(x)), x)
    pcm = (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes()
    r = KaldiRecognizer(model(recorder_dir), 16000)
    r.SetWords(True)
    for i in range(0, len(pcm), 8000):
        r.AcceptWaveform(pcm[i:i + 8000])
    w = json.loads(r.FinalResult()).get("result", [])
    return (w[0]["start"], w[-1]["end"]) if w else None
