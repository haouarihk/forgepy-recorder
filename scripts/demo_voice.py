#!/usr/bin/env python3
"""Make a synthetic recording session (espeak-ng) so you can try `forge build` without a microphone.
Usage: .venv/bin/python scripts/demo_voice.py examples/hello"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "recorder")]
from audio import Session
from scripttext import split_takes
from vf.config import Chapter

if len(sys.argv) != 2:
    raise SystemExit(__doc__)
if not shutil.which("espeak-ng"):
    raise SystemExit("this needs espeak-ng")
ch = Chapter(sys.argv[1])
takes = split_takes(open(ch.script).read())
session = Session(ROOT / "recorder" / "recordings", ch.id, takes)
with tempfile.TemporaryDirectory() as tmp:
    for i, line in enumerate(takes):
        wav = f"{tmp}/line.wav"
        subprocess.run(["espeak-ng", "-s", "150", "-v", "en-us", "-w", wav, line], check=True)
        x, sr = sf.read(wav, dtype="float32")
        x = resample_poly(x, 48000, sr).astype("float32") * 0.6
        pad = np.zeros(9600, "float32")
        session.add_attempt(i, np.concatenate([pad, x, pad]))
print("demo session written to", session.dir)
