"""Teleprompter-style script view: every line of the script in ONE scrolling column.

The line being read is highlighted and kept in the upper third of the view, finished lines are dimmed with a
check mark, and the selected line expands into a small detail panel (waveform, attempts, play, re-record).
"""
import html

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                             QSizePolicy, QVBoxLayout, QWidget)

from widgets import Waveform

VIEW_STYLE = """
QScrollArea { border:none; background:#0f1114; }
QWidget#canvas { background:#0f1114; }
QFrame#row { background:#14171c; border:1px solid #1d222b; border-left:5px solid #232a35; border-radius:10px; }
QFrame#row[state="done"] { background:#12151a; border-left:5px solid #2ea043; }
QFrame#row[state="current"] { background:#1a2332; border:1px solid #2c3d57; border-left:5px solid #f2cc60; }
QFrame#row[state="recording"] { background:#241a1d; border:1px solid #5a2a2e; border-left:5px solid #f85149; }
QLabel#num { color:#566070; font-size:13px; font-weight:bold; background:transparent; }
QLabel#text { background:transparent; }
QLabel#status { color:#566070; font-size:12px; background:transparent; }
QLabel#status[state="done"] { color:#56d364; }
QLabel#status[state="recording"] { color:#ff7b72; font-weight:bold; }
QFrame#detail { background:transparent; border:none; }
QPushButton[class="chip"] { padding:3px 10px; border-radius:11px; background:#202633; border:1px solid #2f3747; }
QPushButton[class="chip"]:checked { background:#1f6feb; border-color:#388bfd; color:white; }
QPushButton#primaryAct { background:#8f2b26; border-color:#b3463f; font-weight:bold; }
QPushButton#primaryAct:hover { background:#a8332d; }
QScrollBar:vertical { background:#0f1114; width:12px; margin:0; }
QScrollBar::handle:vertical { background:#2b3340; border-radius:6px; min-height:40px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
"""

COL_SPOKEN = "#56d364"
COL_TODO = "#e6edf3"
COL_DONE = "#6e7681"


def _polish(w):
    w.style().unpolish(w)
    w.style().polish(w)


class LineRow(QFrame):
    def __init__(self, index, text, view):
        super().__init__()
        self.index, self.text, self.view = index, text, view
        self.segment_end = False
        self.setObjectName("row")
        self.setProperty("state", "todo")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.attempts = []          # list of dicts from the manifest
        self.selected_attempt = None
        self.is_current = False
        self.is_recording = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 16, 10)
        outer.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(14)
        outer.addLayout(top)
        self.num = QLabel(f"{index + 1:02d}")
        self.num.setObjectName("num")
        self.num.setFixedWidth(30)
        self.num.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        top.addWidget(self.num)
        self.label = QLabel()
        self.label.setObjectName("text")
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self.label.setStyleSheet("font-size:27px;")
        top.addWidget(self.label, 1)
        self.status = QLabel("not recorded")
        self.status.setObjectName("status")
        self.status.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        self.status.setMinimumWidth(150)
        top.addWidget(self.status)

        # --- detail panel (selected line only, while idle)
        self.detail = QFrame()
        self.detail.setObjectName("detail")
        d = QVBoxLayout(self.detail)
        d.setContentsMargins(44, 4, 0, 0)
        d.setSpacing(8)
        self.wave = Waveform()
        self.wave.setMinimumHeight(64)
        self.wave.setMaximumHeight(64)
        d.addWidget(self.wave)
        self.warn = QLabel("")
        d.addWidget(self.warn)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chips_box = chips
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self.chip_group.idClicked.connect(lambda k: view.attemptSelected.emit(self.index, k))
        self.chip_label = QLabel("Attempt:")
        self.chip_label.setStyleSheet("color:#8b949e;background:transparent;")
        chips.addWidget(self.chip_label)
        chips.addStretch(1)
        d.addLayout(chips)
        acts = QHBoxLayout()
        acts.setSpacing(8)
        self.b_play = QPushButton("Play  [P]")
        self.b_play.setProperty("class", "act")
        self.b_play.clicked.connect(lambda: view.playRequested.emit(self.index))
        self.b_re = QPushButton("Re-record this line  [R]")
        self.b_re.setObjectName("primaryAct")
        self.b_re.clicked.connect(lambda: view.rerecordRequested.emit(self.index))
        self.b_from = QPushButton("Record from this line onward  [Shift+R]")
        self.b_from.clicked.connect(lambda: view.recordFromRequested.emit(self.index))
        for b in (self.b_re, self.b_from, self.b_play):
            acts.addWidget(b)
        acts.addStretch(1)
        d.addLayout(acts)
        outer.addWidget(self.detail)
        self.detail.hide()
        self._chips = []

    def set_detail_visible(self, show):
        self.detail.setVisible(show)
        self.detail.setMinimumSize(0, 0)
        for lay in (self.detail.layout(), self.layout()):
            lay.invalidate()
            lay.activate()
        self.updateGeometry()
        if self.view.canvas.layout():
            self.view.canvas.layout().invalidate()

    # ---- appearance --------------------------------------------------
    def mousePressEvent(self, e):
        self.view.lineClicked.emit(self.index)
        super().mousePressEvent(e)

    def update_state(self):
        st = "recording" if self.is_recording else "current" if self.is_current else "done" if self.attempts else "todo"
        if self.property("state") != st:
            self.setProperty("state", st)
            _polish(self)
            self.status.setProperty("state", st if st in ("done", "recording") else "todo")
            _polish(self.status)
        n = len(self.attempts)
        if self.is_recording:
            self.status.setText("● RECORDING")
        elif n:
            dur = self.attempts[self.selected_attempt if self.selected_attempt is not None else -1]["duration_s"]
            self.status.setText(f"✓ {n} take{'s' if n > 1 else ''}  ·  {dur:.1f} s")
        else:
            self.status.setText("not recorded")
        self.status.setProperty("state", st if st in ("done", "recording") else ("done" if n else "todo"))
        _polish(self.status)
        self.num.setText("✓" if n and not self.is_recording else f"{self.index + 1:02d}")
        self.num.setStyleSheet("color:#56d364;font-size:17px;font-weight:bold;" if n and not self.is_recording else "")

    def set_text_html(self, tracker=None):
        """Render the line, lighting up the words recognised so far (tracker) when it is the current line."""
        dim = bool(self.attempts) and not self.is_current
        base = COL_DONE if dim else COL_TODO
        pause = ("&nbsp; <span style='background-color:#58a6ff;color:#0f1114;font-weight:bold'>"
                 "&nbsp;PAUSE, BREATHE&nbsp;</span>" if self.segment_end else "")
        if tracker is None:
            self.label.setText(f"<div style='color:{base};line-height:135%'>{html.escape(self.text)}{pause}</div>")
            return
        spoken = tracker.spoken_token_count()
        nxt = tracker.next_token_index()
        out, last = [], 0
        for k, t in enumerate(tracker.tokens):
            out.append(html.escape(self.text[last:t.start]))
            w = html.escape(t.text)
            if k < spoken:
                out.append(f"<span style='color:{COL_SPOKEN}'>{w}</span>")
            elif k == nxt and self.is_recording:
                out.append(f"<span style='background-color:#f2cc60;color:#111'>{w}</span>")
            elif k == nxt:
                out.append(f"<span style='color:#f2cc60'><u>{w}</u></span>")
            else:
                out.append(f"<span style='color:{base}'>{w}</span>")
            last = t.end
        out.append(html.escape(self.text[last:]))
        self.label.setText(f"<div style='line-height:135%'>{''.join(out)}{pause}</div>")

    def set_attempts(self, attempts, selected):
        self.attempts, self.selected_attempt = attempts, selected
        for c in self._chips:
            self.chip_group.removeButton(c)
            self.chips_box.removeWidget(c)
            c.hide()
            c.setParent(None)
            c.deleteLater()
        self._chips = []
        for k, a in enumerate(attempts):
            c = QPushButton(f"{k + 1}   {a['duration_s']:.1f}s")
            c.setProperty("class", "chip")
            c.setCheckable(True)
            c.setChecked(k == selected)
            c.setToolTip(f"{a['file']}   peak {a['peak_dbfs']:.0f} dBFS")
            self.chip_group.addButton(c, k)
            self.chips_box.insertWidget(1 + k, c)
            self._chips.append(c)
        self.chip_label.setVisible(bool(attempts))
        self.b_play.setVisible(bool(attempts))
        self.wave.setVisible(bool(attempts))
        self.warn.setVisible(bool(attempts))


class ScriptView(QScrollArea):
    lineClicked = pyqtSignal(int)
    rerecordRequested = pyqtSignal(int)
    recordFromRequested = pyqtSignal(int)
    attemptSelected = pyqtSignal(int, int)
    playRequested = pyqtSignal(int)

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(VIEW_STYLE)
        self.canvas = QWidget()
        self.canvas.setObjectName("canvas")
        self.lay = QVBoxLayout(self.canvas)
        self.lay.setContentsMargins(24, 10, 24, 10)
        self.lay.setSpacing(8)
        self.setWidget(self.canvas)
        self.rows: list[LineRow] = []
        self.top_pad = QWidget(); self.top_pad.setStyleSheet("background:transparent")
        self.bottom_pad = QWidget(); self.bottom_pad.setStyleSheet("background:transparent")
        self.empty = QLabel("Open or paste a script to begin.")
        self.empty.setStyleSheet("color:#666;font-size:20px;background:transparent;")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.anim = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self.anim.setDuration(320)
        self.anim.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self.current = -1
        self._rebuild_pads()

    def _rebuild_pads(self):
        h = self.viewport().height()
        self.top_pad.setFixedHeight(int(h * 0.12))
        self.bottom_pad.setFixedHeight(int(h * 0.6))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._rebuild_pads()

    def set_lines(self, lines, ends=None):
        ends = ends or {}
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
        self.rows = []
        self.current = -1
        if not lines:
            self.lay.addWidget(self.empty)
            return
        self.lay.addWidget(self.top_pad)
        for i, t in enumerate(lines):
            r = LineRow(i, t, self)
            r.segment_end = i in ends
            r.set_text_html()
            self.rows.append(r)
            self.lay.addWidget(r)
            if i in ends:
                gap = QLabel(f"end of segment  \u00b7  next: {ends[i]}")
                gap.setAlignment(Qt.AlignmentFlag.AlignCenter)
                gap.setStyleSheet("color:#58a6ff;font-size:15px;font-weight:bold;background:transparent;"
                                  "border-top:2px dashed #58a6ff;margin:14px 0 18px 0;padding-top:6px;")
                self.lay.addWidget(gap)
        self.lay.addWidget(self.bottom_pad)
        self.lay.addStretch(1)
        self._rebuild_pads()

    def scroll_to(self, i, animate=True):
        if not (0 <= i < len(self.rows)):
            return
        QTimer.singleShot(0, lambda: self._do_scroll(i, animate))
        QTimer.singleShot(60, lambda: self._do_scroll(i, animate))   # again once the detail panel has its size

    def _do_scroll(self, i, animate):
        if not (0 <= i < len(self.rows)):
            return
        sb = self.verticalScrollBar()
        r = self.rows[i]
        target = max(0, min(sb.maximum(), r.y() - int(self.viewport().height() * 0.26)))
        if abs(target - sb.value()) < 3:
            return
        self.anim.stop()
        if animate and self.isVisible():
            self.anim.setStartValue(sb.value())
            self.anim.setEndValue(target)
            self.anim.start()
        else:
            sb.setValue(target)
