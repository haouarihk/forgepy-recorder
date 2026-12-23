#!/usr/bin/env python3
"""Voiceover Tool - continuous teleprompter + lossless recorder + offline script follower."""
import queue
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
from PyQt6.QtCore import QSettings, Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
                             QVBoxLayout, QWidget)

import audio
from audio import MicStream, Session, db, envelope
from continuous import StreamCutter
from scriptview import ScriptView
from scripttext import split_takes, segment_ends
from stt import SttWorker, find_model
from tracker import ScriptTracker
from widgets import Meter, Waveform

APP_DIR = Path(__file__).resolve().parent
REC_DIR = APP_DIR / "recordings"

STYLE = """
QWidget { background:#16181d; color:#e6e6e6; font-size:14px; }
QPushButton { background:#2a2f3a; border:1px solid #3a4150; border-radius:6px; padding:7px 14px; }
QPushButton:hover { background:#353c4b; }
QPushButton:disabled { color:#666; }
QPushButton#rec { background:#b3261e; border-color:#d9453c; font-weight:bold; font-size:15px; padding:9px 22px; }
QPushButton#rec[recording="true"] { background:#e53935; }
QComboBox, QPlainTextEdit { background:#1e2128; border:1px solid #333a47; border-radius:5px; padding:3px; }
QFrame#bar { background:#16181d; border-top:1px solid #272c36; }
"""


class PasteDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Paste script")
        self.resize(700, 500)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Paste your narration. Each sentence / line becomes a take."))
        self.edit = QPlainTextEdit()
        lay.addWidget(self.edit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Voiceover Tool")
        self.resize(1280, 860)
        self.settings = QSettings("voiceover-tool", "voiceover-tool")
        self.takes: list[str] = []
        self.script_name = "script"
        self.session: Session | None = None
        self.cur = 0                      # selected line (while recording: the line being read)
        self.tracker: ScriptTracker | None = None
        self.mic = MicStream()
        self.recording = False
        self.mode = "manual"              # 'manual' (one take, Space start/stop) | 'stream' (continuous)
        self.cutter: StreamCutter | None = None
        self.rec_path = None
        self.rec_start = 0.0
        self.stt: SttWorker | None = None
        self.stt_status = "off"
        self.last_heard = ""
        self.last_stt_event = 0.0
        self._flushed = False
        self._last_flush = 0.0
        self._stopping = False
        self._build()
        self._shortcuts()
        self.refresh_devices(restore=True)
        self._start_stt_if_enabled()
        self.timer = QTimer(interval=33)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    # ---------------- UI -----------------------------------------------
    def _build(self):
        c = QWidget(); self.setCentralWidget(c)
        root = QVBoxLayout(c)
        root.setContentsMargins(10, 8, 10, 6)

        top = QHBoxLayout(); root.addLayout(top)
        b = QPushButton("Open script..."); b.clicked.connect(self.open_script); top.addWidget(b)
        b = QPushButton("Paste script..."); b.clicked.connect(self.paste_script); top.addWidget(b)
        top.addSpacing(18)
        top.addWidget(QLabel("Microphone:"))
        self.dev = QComboBox(); self.dev.setMinimumWidth(320)
        self.dev.activated.connect(self.on_device); top.addWidget(self.dev)
        b = QPushButton("Refresh"); b.clicked.connect(lambda: self.refresh_devices(restore=False)); top.addWidget(b)
        self.meter = Meter(); top.addWidget(self.meter, 1)
        self.peaklbl = QLabel("-inf dB"); self.peaklbl.setMinimumWidth(70); top.addWidget(self.peaklbl)
        self.fmt = QComboBox(); self.fmt.addItems(list(audio.FORMATS))
        self.fmt.setCurrentText(self.settings.value("format", "24-bit PCM"))
        self.fmt.setToolTip("Saved as 48 kHz mono WAV")
        top.addWidget(self.fmt)

        self.header = QLabel("Load a script to begin"); self.header.setStyleSheet("color:#8b949e;padding:4px 2px;")
        root.addWidget(self.header)
        self.view = ScriptView(); root.addWidget(self.view, 1)
        self.view.lineClicked.connect(self.on_line_clicked)
        self.view.rerecordRequested.connect(self.rerecord_line)
        self.view.recordFromRequested.connect(self.record_from_line)
        self.view.attemptSelected.connect(self.on_attempt)
        self.view.playRequested.connect(lambda i: (self.goto(i), self.play_take()))
        self.view.set_lines([])

        self.live = Waveform(); self.live.setMaximumHeight(46); self.live.setMinimumHeight(46)
        root.addWidget(self.live); self.live.hide()

        row = QHBoxLayout(); root.addLayout(row)
        self.recbtn = QPushButton("Record  [Space]"); self.recbtn.setObjectName("rec")
        self.recbtn.setToolTip("Record from the selected line onward. Just keep reading: every line becomes its own take.")
        self.recbtn.clicked.connect(self.toggle_record); row.addWidget(self.recbtn)
        self.skipbtn = QPushButton("Next line  [Down]"); self.skipbtn.clicked.connect(lambda: self.move(1))
        self.skipbtn.setToolTip("Idle: select the next line. While recording: cut here and go on with the next line "
                                "(use it if the recogniser did not notice the end of a line).")
        row.addWidget(self.skipbtn)
        self.recind = QLabel("idle"); self.recind.setMinimumWidth(190); row.addWidget(self.recind)
        row.addStretch()
        self.playall = QPushButton("Play all"); self.playall.clicked.connect(self.play_all); row.addWidget(self.playall)
        b = QPushButton("Export combined"); b.clicked.connect(self.export); row.addWidget(b)
        b = QPushButton("Open folder"); b.clicked.connect(self.open_folder); row.addWidget(b)

        row2 = QHBoxLayout(); root.addLayout(row2)
        self.autobox = QCheckBox("Continuous mode")
        self.autobox.setToolTip("Press Record once and keep reading line after line: the app follows you, cuts the one "
                                "continuous recording into a take per line and notices when you redo a line.\n"
                                "Off: Space records one line, Space stops it (manual).")
        self.autobox.setChecked(self.settings.value("continuous", "true") == "true")
        self.autobox.toggled.connect(self.on_auto_toggle)
        row2.addWidget(self.autobox)
        self.sttbox = QCheckBox("Follow script (STT)")
        self.sttbox.setChecked(self.settings.value("stt", "true") == "true")
        self.sttbox.toggled.connect(self.on_stt_toggle); row2.addWidget(self.sttbox)
        self.sttind = QLabel(); self.sttind.setMinimumWidth(190); row2.addWidget(self.sttind)
        self.heard = QLabel(""); self.heard.setStyleSheet("color:#8b949e;"); row2.addWidget(self.heard, 1)
        self.warn = QLabel(""); row2.addWidget(self.warn)

        self.status = self.statusBar()

    def _shortcuts(self):
        def sc(keys, fn):
            for k in keys:
                QShortcut(QKeySequence(k), self, activated=fn)
        sc(["Space"], self.toggle_record)
        sc(["Escape"], self.stop_record)
        sc(["Down", "Right", "Return", "Enter"], lambda: self.move(1))
        sc(["Up", "Left"], lambda: self.move(-1))
        sc(["R"], lambda: self.rerecord_line(self.cur))
        sc(["Shift+R"], lambda: self.record_from_line(self.cur))
        sc(["P"], self.play_take)
        sc(["Ctrl+O"], self.open_script)

    # ---------------- devices ------------------------------------------
    def refresh_devices(self, restore):
        try:
            devs = audio.list_input_devices()
        except Exception as e:
            devs = []
            self.status.showMessage(f"Could not list audio devices: {e}")
        self.dev.blockSignals(True)
        self.dev.clear()
        for i, label in devs:
            self.dev.addItem(label, i)
        last = self.settings.value("device_label", "")
        sel = self.dev.findText(last) if last else -1
        if sel < 0:
            for key in ("pipewire", "default"):
                sel = next((k for k in range(self.dev.count()) if self.dev.itemText(k).lower().startswith(key)), -1)
                if sel >= 0:
                    break
        if sel >= 0:
            self.dev.setCurrentIndex(sel)
        self.dev.blockSignals(False)
        if self.dev.count():
            self.on_device()

    def on_device(self, *_):
        if self.recording:
            self.stop_record()
        idx = self.dev.currentData()
        if idx is None:
            return
        try:
            self.mic.open(idx)
            self.settings.setValue("device_label", self.dev.currentText())
            self.status.showMessage(f"Mic open: {self.dev.currentText()}  (48 kHz, mono)")
        except Exception as e:
            self.status.showMessage(f"Cannot open this device at 48 kHz: {e}")

    # ---------------- script -------------------------------------------
    def open_script(self):
        start = self.settings.value("last_dir", str(APP_DIR))
        path, _ = QFileDialog.getOpenFileName(self, "Open script", start, "Text (*.txt *.md);;All files (*)")
        if path:
            self.settings.setValue("last_dir", str(Path(path).parent))
            self.load_text(Path(path).read_text(errors="replace"), Path(path).stem)

    def paste_script(self):
        d = PasteDialog(self)
        if d.exec():
            self.load_text(d.edit.toPlainText(), "pasted")

    def load_text(self, text, name):
        if self.recording:
            self.stop_record()
        takes = split_takes(text)
        if not takes:
            QMessageBox.warning(self, "Empty script", "No sentences found.")
            return
        self.takes, self.script_name, self.session, self.cur = takes, name, None, 0
        self.session = Session.resume(REC_DIR, name, takes)
        self.view.set_lines(takes, segment_ends(text))
        for i in range(len(takes) if self.session else 0):
            self.cur = -1
            self.refresh_row(i)
        self.cur = -1
        todo = [i for i, t in enumerate(self.session.takes) if not t["attempts"]] if self.session else []
        self.goto(todo[0] if todo else 0)

    # ---------------- selection / rendering ----------------------------
    def goto(self, i):
        if i < 0 or i >= len(self.takes) or (self.recording and self.mode == "stream"):
            return
        if self.recording:
            self.stop_record()
        old, self.cur = self.cur, i
        self.tracker = ScriptTracker(self.takes[i])
        for k in {old, i}:
            if 0 <= k < len(self.takes):
                self.refresh_row(k)
        self.update_header()
        self.view.scroll_to(i)

    def move(self, d):
        if self.recording and self.mode == "stream":
            if d > 0 and self.cutter:
                self.cutter.force_next()
                self._sync_cur()
            return
        if self.takes and 0 <= self.cur + d < len(self.takes):
            self.goto(self.cur + d)

    def on_line_clicked(self, i):
        if not self.recording:
            self.goto(i)

    def update_header(self):
        if not self.takes:
            return
        done = sum(1 for t in (self.session.takes if self.session else []) if t["attempts"])
        self.header.setText(f"{self.script_name}   -   line {self.cur + 1} / {len(self.takes)}   -   "
                            f"{done} recorded" + (f"   -   session: {self.session.dir.name}" if self.session else ""))

    def refresh_row(self, i):
        r = self.view.rows[i]
        t = self.session.takes[i] if self.session else None
        r.set_attempts(t["attempts"] if t else [], t["selected"] if t else None)
        r.is_current = i == self.cur
        r.is_recording = self.recording and i == self.cur
        r.update_state()
        r.set_text_html(self.tracker if r.is_current and self.recording else None)
        show = r.is_current and not self.recording
        if r.detail.isHidden() == show:
            r.set_detail_visible(show)
            self.view.scroll_to(self.cur, animate=False) if show and i == self.cur else None
        if show and r.attempts:
            self.show_take(i)

    def render_cur(self):
        if 0 <= self.cur < len(self.takes) and self.tracker is not None:
            self.view.rows[self.cur].set_text_html(self.tracker)

    def _sync_cur(self):
        """Continuous mode: make the highlighted line follow the recogniser."""
        if not self.cutter:
            return
        f = self.cutter.follower
        if f.cur != self.cur:
            old, self.cur = self.cur, f.cur
            self.tracker = f.tr
            self.refresh_row(old)
            self.refresh_row(self.cur)
            self.update_header()
            self.view.scroll_to(self.cur)
        else:
            self.tracker = f.tr
        self.render_cur()

    # ---------------- recording ----------------------------------------
    def _ensure_session(self):
        if self.session is None:
            REC_DIR.mkdir(exist_ok=True)
            self.session = Session(REC_DIR, self.script_name, self.takes, audio.FORMATS[self.fmt.currentText()])

    def on_auto_toggle(self, v):
        self.settings.setValue("continuous", "true" if v else "false")
        if v and not self.sttbox.isChecked():
            self.status.showMessage("Continuous mode needs 'Follow script (STT)' on: it listens for the end of each line.")

    def toggle_record(self):
        if self.recording:
            self.stop_record()
        else:
            self.record_from_line(self.cur) if self.autobox.isChecked() else self.start_record()

    def stt_usable(self):
        return self.stt is not None and self.stt.ready.is_set() and self.sttbox.isChecked()

    def rerecord_line(self, i):
        """Re-record just line i (new attempt, old ones kept); stops after that line."""
        if self.recording:
            self.stop_record()
        if not (0 <= i < len(self.takes)):
            return
        self.goto(i)
        if self.autobox.isChecked() and self.stt_usable():
            self.start_stream(i, stop_after=True)
        else:
            self.start_record()

    def record_from_line(self, i):
        """Continuous recording starting at line i; keeps going line after line."""
        if self.recording:
            return
        if not (0 <= i < len(self.takes)):
            return
        self.goto(i)
        if self.stt_usable():
            self.start_stream(i, stop_after=False)
        else:
            self.status.showMessage("Continuous mode needs the speech model (STT) to be ready: recording this line "
                                    "manually instead. Press Space again to stop.")
            self.start_record()

    def _prepare(self):
        if not self.takes or self.mic.stream is None:
            self.status.showMessage("Pick a working microphone and load a script first.")
            return False
        self.player_stop()
        self.settings.setValue("format", self.fmt.currentText())
        self._ensure_session()
        self.session.subtype = audio.FORMATS[self.fmt.currentText()]
        self.last_heard = ""
        return True

    def _stt_reset(self):
        while not self.stt.in_q.empty():
            try: self.stt.in_q.get_nowait()
            except queue.Empty: break
        self.stt.in_q.put("reset")
        t0 = time.monotonic()                      # drop stale results: wait for the worker's reset marker
        while time.monotonic() - t0 < 1.0:
            try:
                item = self.stt.out_q.get(timeout=0.05)
            except queue.Empty:
                continue
            if item[0] == "reset":
                break
            if item[0] == "status":
                self.stt_status = item[1]

    def _mark_recording(self, on):
        self.recording = on
        self.recbtn.setText("Stop  [Space]" if on else "Record  [Space]")
        self.recbtn.setProperty("recording", on)
        self.recbtn.style().unpolish(self.recbtn); self.recbtn.style().polish(self.recbtn)
        self.live.setVisible(on)
        self.refresh_row(self.cur)

    def start_record(self):
        """Manual mode: record exactly one take of the selected line (Space starts, Space stops)."""
        if not self._prepare():
            return
        self.mode, self.cutter = "manual", None
        self.rec_path = self.session.next_attempt_path(self.cur)
        self.tracker = ScriptTracker(self.takes[self.cur])
        use_stt = self.stt_usable()
        if use_stt:
            self._stt_reset()
        self.mic.start_recording(self.rec_path, self.session.subtype, self.stt.in_q if use_stt else None)
        self.rec_start = time.monotonic()
        self._mark_recording(True)

    def start_stream(self, line, stop_after):
        """Continuous mode: ONE raw recording; the cutter splits it into per-line attempts as you read."""
        if not self._prepare():
            return
        self.mode = "stream"
        self.tracker = ScriptTracker(self.takes[line])
        self._stt_reset()
        n = len(list(self.session.dir.glob("stream_*.wav"))) + 1
        raw = self.session.dir / f"stream_{n:02d}.wav"
        self.cutter = StreamCutter(self.mic, self.session, self.takes, line, stop_after,
                                   on_saved=self._on_saved, on_note=self.status.showMessage)
        self.tracker = self.cutter.follower.tr
        self.mic.start_stream(raw, self.session.subtype, self.stt.in_q)
        self.rec_start = time.monotonic()
        self._mark_recording(True)

    def _on_saved(self, line, n, dur, peak, quiet):
        self.status.showMessage(f"Line {line + 1}: saved attempt {n} ({dur:.1f}s, peak {db(peak):.1f} dBFS)"
                                + ("" if quiet else "  - no pause after it, the tail is not quiet"))
        if not self.recording or line != self.cur:
            self.refresh_row(line)
        else:
            self.view.rows[line].set_attempts(self.session.takes[line]["attempts"], self.session.takes[line]["selected"])
            self.view.rows[line].update_state()
        self.view.rows[line].set_text_html(None)
        self.update_header()

    def stop_record(self):
        if not self.recording or self._stopping:
            return
        self._stopping = True
        try:
            if self.mode == "stream":
                self._stop_stream()
            else:
                self._stop_manual()
        finally:
            self._stopping = False

    def _stop_manual(self):
        self.recording = False
        i = self.cur
        frames, peak = self.mic.stop_recording()
        self._mark_recording(False)
        if frames == 0:
            self.status.showMessage("Nothing recorded.")
            return
        self.session.commit(i, self.rec_path, frames, peak)
        self.session.export_combined()
        n = len(self.session.takes[i]["attempts"])
        self.status.showMessage(f"Saved {self.rec_path.name}  ({frames / audio.SAMPLE_RATE:.1f}s, peak {db(peak):.1f} dBFS, "
                                f"attempt {n}; previous attempts kept)")
        self.refresh_row(i)
        self.update_header()

    def _stop_stream(self):
        frames, peak = self.mic.stop_stream()           # the raw file is complete; samples stay in memory to cut
        cutter = self.cutter
        if self.stt_usable():                          # let the recogniser finish the last words
            self._flushed = False
            self.stt.in_q.put("flush")
            t0 = time.monotonic()
            while not self._flushed and time.monotonic() - t0 < 3.0:
                QApplication.processEvents()
                self._poll_stt()
                time.sleep(0.01)
        if cutter:
            cutter.finish()
        self.recording = False
        self.mic.release_stream()
        self.cutter = None
        self._mark_recording(False)
        if self.session:
            self.session.export_combined()
        for k in range(len(self.takes)):
            self.refresh_row(k) if k != self.cur else None
        self.update_header()
        n = len(cutter.saved) if cutter else 0
        self.status.showMessage(f"Stopped. {n} attempt(s) saved; the full uncut recording is in the session folder.")

    # ---------------- attempts / waveform ------------------------------
    def on_attempt(self, line, k):
        if self.session:
            self.session.select(line, k)
            self.session.export_combined()
            self.refresh_row(line)

    def show_take(self, i):
        r = self.view.rows[i]
        p = self.session.selected_file(i) if self.session else None
        if p is None or not p.exists():
            r.wave.set_env([])
            return
        data, _ = sf.read(str(p), dtype="float32")
        r.wave.set_env(envelope(data, 1600))
        self._peak_warning(r.warn, float(np.max(np.abs(data))) if len(data) else 0.0)

    def _peak_warning(self, lab, peak):
        d = db(peak)
        if peak >= 0.98:
            lab.setText(f"CLIPPING - peak {d:.1f} dBFS. Lower the mic gain and re-record (R).")
            lab.setStyleSheet("background:#8b1a14;color:white;padding:2px 8px;border-radius:4px;")
        elif d < -30:
            lab.setText(f"Very quiet - peak {d:.1f} dBFS. Raise the mic gain or move closer.")
            lab.setStyleSheet("background:#6b5200;color:white;padding:2px 8px;border-radius:4px;")
        else:
            lab.setText(f"Peak {d:.1f} dBFS - good")
            lab.setStyleSheet("color:#56d364;background:transparent;")

    # ---------------- playback -----------------------------------------
    def player_stop(self):
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass

    def _play(self, path):
        import sounddevice as sd
        if self.recording:
            return
        data, sr = sf.read(str(path), dtype="float32")
        sd.stop()
        sd.play(data, sr)

    def play_take(self):
        p = self.session.selected_file(self.cur) if self.session else None
        if p and p.exists():
            self._play(p)
        else:
            self.status.showMessage("This line has no recording yet.")

    def play_all(self):
        if not self.session:
            return
        out = self.session.export_combined()
        if self.session.combined["duration_s"] > 0:
            self._play(out)
        else:
            self.status.showMessage("Nothing recorded yet.")

    def export(self):
        if not self.session:
            return
        out = self.session.export_combined()
        self.status.showMessage(f"Exported {out}")

    def open_folder(self):
        d = self.session.dir if self.session else REC_DIR
        d.mkdir(exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    # ---------------- STT ----------------------------------------------
    def on_stt_toggle(self, on):
        self.settings.setValue("stt", "true" if on else "false")
        if on:
            self._start_stt_if_enabled()

    def _start_stt_if_enabled(self):
        if not self.sttbox.isChecked() or self.stt is not None:
            return
        if find_model() is None:
            self.stt_status = "error: model missing (see README)"
            return
        self.stt_status = "loading"
        self.stt = SttWorker(audio.SAMPLE_RATE)
        self.stt.start()

    def _poll_stt(self):
        if not self.stt:
            return
        while True:
            try:
                item = self.stt.out_q.get_nowait()
            except queue.Empty:
                return
            kind, val = item[0], item[1]
            if kind == "status":
                self.stt_status = val
                continue
            if kind == "flushed":
                self._flushed = True
                continue
            if not self.recording:
                continue
            if kind == "words":
                if self.cutter:
                    self.cutter.feed(val, item[2])
                    self._sync_cur()
                continue
            self.last_stt_event = time.monotonic()
            if val:
                self.last_heard = val
            if self.mode == "manual" and self.tracker is not None:     # highlight only; no auto-stop
                if self.tracker.feed(val, final=kind == "final") or kind == "final":
                    self.render_cur()

    # ---------------- periodic UI update -------------------------------
    def _tick(self):
        pk = self.mic.peak if time.monotonic() - self.mic.last_block_time < 0.3 else 0.0
        d = db(pk)
        self.meter.set_level(d)
        self.peaklbl.setText(f"{d:5.1f} dB" if pk > 0 else "-inf dB")
        self._poll_stt()
        if self.recording and not self._stopping:
            now = time.monotonic()
            if self.cutter:
                self.cutter.tick()
                self._sync_cur()
                f = self.cutter.follower
                if f.want_flush and now - self._last_flush > 0.8 and self.stt:
                    self._last_flush = now
                    self.stt.in_q.put("flush")
                if f.done:
                    self.stop_record()
                    return
            el = now - self.rec_start
            where = f"  ·  line {self.cur + 1}/{len(self.takes)}" if self.mode == "stream" else ""
            self.recind.setText(f"● REC {el:5.1f}s{where}")
            self.recind.setStyleSheet("color:#ff5555;font-weight:bold;")
            self.live.set_env(list(self.mic.env)[-1500:], recording=True)
            if pk >= 0.98:
                self.warn.setText("CLIPPING"); self.warn.setStyleSheet("background:#8b1a14;color:white;padding:2px 8px;")
            if self.mic.overflows:
                self.status.showMessage(f"Warning: {self.mic.overflows} input overflow(s) reported by the audio system")
        elif not self.recording:
            self.recind.setText("idle"); self.recind.setStyleSheet("color:#8b949e;")
            self.warn.setText("")
        s = self.stt_status
        if not self.sttbox.isChecked():
            txt, col = "STT off", "#8b949e"
        elif s == "loading":
            txt, col = "STT loading model...", "#d29922"
        elif s.startswith("error"):
            txt, col = "STT unavailable", "#f85149"; self.sttind.setToolTip(s)
        elif self.recording and self.stt and self.stt.ready.is_set():
            hot = time.monotonic() - self.last_stt_event < 1.5 or pk > 0.02
            txt, col = ("● Listening", "#3fb950") if hot else ("○ Listening (silence)", "#7ee787")
        else:
            txt, col = "STT ready (starts when recording)", "#58a6ff"
        self.sttind.setText(txt); self.sttind.setStyleSheet(f"color:{col};font-weight:bold;")
        self.heard.setText(f"heard: {self.last_heard[-70:]}" if self.recording else "")

    def closeEvent(self, e):
        if self.recording:
            self.stop_record()
        self.player_stop()
        self.mic.close()
        if self.stt:
            self.stt.stop()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    w = Main()
    w.show()
    if len(sys.argv) > 1 and Path(sys.argv[1]).exists():
        w.load_text(Path(sys.argv[1]).read_text(errors="replace"), Path(sys.argv[1]).stem)
    elif (APP_DIR / "example_script.txt").exists():
        w.load_text((APP_DIR / "example_script.txt").read_text(), "example_script")
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
