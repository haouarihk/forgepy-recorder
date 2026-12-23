"""Offscreen GUI smoke test (no microphone): continuous script view, continuous recording through the real
MicStream.process_block path, manual fallback, re-record of one line, screenshots."""
import os, subprocess, sys, tempfile, time
from pathlib import Path
tmp = tempfile.mkdtemp()
os.environ.update(QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=tmp)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np, soundfile as sf
from scipy.signal import resample_poly
from PyQt6.QtWidgets import QApplication
import app as A
A.REC_DIR = Path(tmp) / "rec"
A.audio.list_input_devices = lambda: []        # never open the real microphone
qa = QApplication([]); qa.setStyleSheet(A.STYLE)
w = A.Main(); w.resize(1280, 860); w.show()
w.mic.stream = object()                        # blocks are fed by hand
SCRIPT = """Use a strong password for every account.
The router is the first line of defense.
Open the file and read the first page.
Turn on automatic updates for everything.
Always lock the door when you leave home.
Keep your backups on a separate machine.
Check the logs every morning.
Write down the password and keep it safe.
Close every port you do not need.
Never share your password with anyone.
Update the system every week.
We need a better plan for the weekend."""
w.load_text(SCRIPT, "smoke")
assert len(w.takes) == 12 and len(w.view.rows) == 12, "all lines must be in the one scrolling view"
w.autobox.setChecked(True)
def pump(sec):
    t = time.time()
    while time.time() - t < sec: qa.processEvents(); time.sleep(0.005)
def synth(text):
    p = Path(tmp) / "t.wav"; subprocess.run(["espeak-ng", "-s", "130", "-v", "en-us", "-w", str(p), text], check=True)
    x, sr = sf.read(str(p), dtype="float32"); return (resample_poly(x, 48000, sr) * 0.6).astype("float32")
def feed(x, until=None, shot=None):
    t0 = time.time()
    for k, i in enumerate(range(0, len(x), 480)):
        w.mic.process_block(x[i:i + 480].copy())
        while time.time() - t0 < (k + 1) * 0.01: qa.processEvents(); time.sleep(0.002)
        if shot and not shot[1] and until(w): w.grab().save(str(shot[0])); shot[1] = True
        if until is None and not w.recording: break
t0 = time.time()
while not w.stt.ready.is_set() and time.time() - t0 < 90: pump(0.1)
print("stt status:", w.stt_status)
pump(0.5); w.grab().save(str(ROOT / "tests" / "screenshot_idle.png"))

# --- continuous recording of lines 1-3 (one press of record)
sil = np.zeros(int(0.35 * 48000), "float32")
x = np.concatenate([np.zeros(24000, "float32")] + [np.concatenate([synth(t), sil]) for t in w.takes[:3]] + [np.zeros(3 * 48000, "float32")])
w.record_from_line(0); assert w.recording and w.mode == "stream"
shot = [ROOT / "tests" / "screenshot_recording.png", False]
t0 = time.time()
for k, i in enumerate(range(0, len(x), 480)):
    w.mic.process_block(x[i:i + 480].copy())
    while time.time() - t0 < (k + 1) * 0.01: qa.processEvents(); time.sleep(0.002)
    if not shot[1] and w.cur == 1 and w.tracker is not None and w.tracker.pos >= 4:
        w.grab().save(str(shot[0])); shot[1] = True
t1 = time.time()
while w.recording and time.time() - t1 < 8 and w.cutter and w.cutter.follower.cur < 3: pump(0.1)
if w.recording: w.stop_record()
s = w.session
print("attempts per line:", [len(t["attempts"]) for t in s.takes])
assert [len(t["attempts"]) for t in s.takes[:3]] == [1, 1, 1], "each of the 3 lines must be its own attempt"
assert all(not t["attempts"] for t in s.takes[3:])
assert shot[1], "never reached line 2 while recording"

# --- re-record only line 2 (stops by itself after that line, older attempt kept)
w.rerecord_line(1); assert w.recording and w.cutter.follower.stop_after
feed(np.concatenate([np.zeros(12000, "float32"), synth(w.takes[1]), np.zeros(3 * 48000, "float32")]), until=None)
t1 = time.time()
while w.recording and time.time() - t1 < 6: pump(0.1)
assert not w.recording, "single-line re-record should stop after the line"
print("attempts per line after re-record of line 2:", [len(t["attempts"]) for t in s.takes[:4]], "| selected:", [t["selected"] for t in s.takes[:3]])
assert len(s.takes[1]["attempts"]) == 2 and s.takes[1]["selected"] == 1 and len(s.takes[0]["attempts"]) == 1 and len(s.takes[2]["attempts"]) == 1

# --- choose the older attempt again from the detail panel
w.on_attempt(1, 0); assert s.takes[1]["selected"] == 0
w.goto(1); pump(0.6)
w.grab().save(str(ROOT / "tests" / "screenshot_done.png"))

# --- manual fallback (continuous mode off): Space starts, Space stops, one take
w.autobox.setChecked(False); w.goto(5)
w.toggle_record(); assert w.recording and w.mode == "manual"
feed(synth(w.takes[5])[:48000], until=lambda _w: False)
w.toggle_record(); assert not w.recording
assert len(s.takes[5]["attempts"]) == 1 and s.takes[5]["selected"] == 0
print("manual take saved:", s.takes[5]["attempts"][0]["file"])
print("combined:", s.export_combined().name, s.combined["duration_s"], "s")
w.close(); print("GUI OK")
