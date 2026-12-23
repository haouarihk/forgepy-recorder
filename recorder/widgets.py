"""Small custom widgets: level meter and waveform."""
import time

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget


class Meter(QWidget):
    """Horizontal dBFS level meter with peak hold."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(22)
        self.setMinimumWidth(220)
        self.level = -90.0
        self.hold = -90.0
        self._hold_t = 0.0

    def set_level(self, d):
        self.level = d
        now = time.monotonic()
        if d >= self.hold or now - self._hold_t > 1.2:
            self.hold, self._hold_t = d, now
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#0f1114"))
        x = lambda d: int(w * (max(-60.0, min(0.0, d)) + 60) / 60)
        col = QColor("#3fb950") if self.level < -12 else QColor("#d29922") if self.level < -3 else QColor("#f85149")
        p.fillRect(0, 3, x(self.level), h - 6, col)
        p.setPen(QPen(QColor("#ffffff"), 2))
        p.drawLine(x(self.hold), 2, x(self.hold), h - 2)
        p.setPen(QColor("#555"))
        for d in (-48, -36, -24, -12, -6):
            p.drawLine(x(d), h - 5, x(d), h)


class Waveform(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(70)
        self.env = []
        self.recording = False
        self.clip = False

    def set_env(self, env, recording=False, clip=False):
        self.env, self.recording, self.clip = env, recording, clip
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#0f1114"))
        mid = h / 2
        p.setPen(QColor("#2a2f3a"))
        p.drawLine(0, int(mid), w, int(mid))
        if not self.env:
            p.setPen(QColor("#555"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "no recording for this line yet")
            return
        env = self.env
        if len(env) > w:  # shrink to pixel columns
            idx = np.linspace(0, len(env), w + 1, dtype=int)
            env = [(min(a for a, _ in env[i:j]), max(b for _, b in env[i:j])) for i, j in zip(idx[:-1], idx[1:]) if j > i]
        step = w / max(len(env), 1) if not self.recording else 1.0
        for i, (lo, hi) in enumerate(env):
            c = QColor("#f85149") if max(abs(lo), abs(hi)) >= 0.98 else QColor("#e5534b" if self.recording else "#58a6ff")
            p.setPen(c)
            x = int(i * step)
            p.drawLine(x, int(mid - hi * mid), x, int(mid - lo * mid) + 1)
