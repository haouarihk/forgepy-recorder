"""Continuous mode must NEVER cut or stop while you are still making speech-level sound, even if the recogniser
already believes the line is complete (this is what used to clip 'on port 8006').
Part 1: the follower's timing logic. Part 2: the offscreen GUI with a loud tone and a premature 'end seen'."""
import os, sys, tempfile, time
from pathlib import Path
tmp = tempfile.mkdtemp()
os.environ.update(QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=tmp)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np
from continuous import StreamFollower

# --- part 1: follower
f = StreamFollower(["First line here now.", "Second line here now."])
ev = f.feed_words([("first", 0.5, 0.8), ("line", 0.8, 1.1), ("here", 1.1, 1.4), ("now", 1.4, 1.8)], True)
assert not ev and f.tr.finished
assert f.tick(now_t=3.0, last_voice_t=2.9) == [], "closed the line although sound was heard 0.1 s ago"
assert f.tick(now_t=3.0, last_voice_t=2.5) == [], "closed before the 0.6 s hold"
ev = f.tick(now_t=3.0, last_voice_t=1.8)
assert ev and ev[0].kind == "close" and abs(ev[0].a - 1.8) < 1e-6 and f.cur == 1, ev
# a word right after the end that is NOT part of the number tail starts the next line
f = StreamFollower(["Open port 8006.", "Next line here today."])
ev = f.feed_words([("open", 0, .3), ("port", .3, .6), ("eighty", .6, 1.0), ("oh", 1.0, 1.1), ("oh", 1.1, 1.2), ("six", 1.2, 1.6)], True)
assert not ev and f.last_end == 1.6, ("spoken number tail must stay in the line", ev, f.last_end)
ev = f.feed_words([("next", 2.0, 2.3)], True)
assert ev and ev[0].kind == "boundary" and ev[0].a == 1.6 and ev[0].b == 2.0, ev
print("follower timing OK")

# --- part 2: GUI
from PyQt6.QtWidgets import QApplication
import app as A
A.REC_DIR = Path(tmp) / "rec"
A.audio.list_input_devices = lambda: []
qa = QApplication([]); qa.setStyleSheet(A.STYLE)
w = A.Main(); w.show(); w.mic.stream = object()
w.load_text("First line here. Second line here. Third line here.", "guard")
w.autobox.setChecked(True)
def pump(sec):
    t = time.time()
    while time.time() - t < sec: qa.processEvents(); time.sleep(0.01)
def feed(sec, amp):
    for _ in range(int(sec * 100)):
        tone = (amp * np.sin(2 * np.pi * 180 * np.arange(480) / 48000)).astype("float32")
        w.mic.process_block(tone); pump(0.01)
t0 = time.time()
while not w.stt.ready.is_set() and time.time() - t0 < 90: pump(0.1)
w.record_from_line(0); assert w.recording
feed(0.5, 0.2)
fo = w.cutter.follower
fo.tr.mark_all(); fo.last_end = w.cutter.now()          # the recogniser says: end of line reached (maybe too early)
feed(1.6, 0.2)                                          # ...but you are still speaking for 1.6 s
assert w.recording and not w.session.takes[0]["attempts"], "cut or stopped while still talking (would clip the last words)"
feed(0.3, 0.0); assert w.recording and not w.session.takes[0]["attempts"], "closed before the silence hold"
feed(1.0, 0.0); pump(0.3)
assert w.session.takes[0]["attempts"] or w.cutter is None or w.cutter.follower.cur == 1, "did not close the line after silence"
print("attempt saved only after silence; take 1 attempts:", len(w.session.takes[0]["attempts"]))
if w.recording: w.stop_record()
print("continuous guard OK")
w.close()
