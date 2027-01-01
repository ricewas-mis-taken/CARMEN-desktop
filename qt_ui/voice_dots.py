"""At the bottom of the screen, over everything: three white dots that jump while Claude works, and a small bar that moves with
his voice while he talks to it. It can't be clicked and never takes the keyboard."""
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

import voice

WIDTH, HEIGHT, MARGIN = 132, 64, 74          # room under it for the line of what it is doing
BARS = 9
SHAPE = (0.35, 0.55, 0.78, 0.95, 1.0, 0.95, 0.78, 0.55, 0.35)        # the middle moves most
LOOK_MS, DRAW_MS = 90, 16
_window = None


def hop(t):
    """Height of a dot, 0 to 1, `t` seconds into its own jump: up, down with a small bounce, then a rest."""
    t %= 1.05
    if t < 0.42:
        return math.sin(math.pi * t / 0.42)
    if t < 0.60:
        return 0.16 * math.sin(math.pi * (t - 0.42) / 0.18)
    return 0.0


class VoiceDots(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setWindowTitle("Claude")
        self.setFixedSize(WIDTH, HEIGHT)
        self._began, self._on_top = 0.0, 0.0
        self._dots, self._bar, self._width = 0.0, 0.0, 74.0          # how much of each is there, and how wide the pill is
        self._heights = [0.0] * BARS
        self._want = ""
        self._look = QTimer(self)
        self._look.timeout.connect(self.look)
        self._look.start(LOOK_MS)
        self._draw = QTimer(self)
        self._draw.setTimerType(Qt.PreciseTimer)
        self._draw.timeout.connect(self._step)

    def look(self):
        want = "bar" if voice.hears() else "dots" if voice.working() else ""
        if want and not self.isVisible():
            self._began = time.monotonic()
            self._come()
        if want == "dots" and self._want != "dots":
            self._began = time.monotonic()
        self._want = want

    def _come(self):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.center().x() - WIDTH // 2, area.bottom() - HEIGHT - MARGIN + 12)
        self.show()
        self.raise_()
        self._on_top = time.monotonic()
        self._draw.start(DRAW_MS)

    def _step(self):
        now, level = time.monotonic(), voice.hears()
        for name, there in (("_dots", self._want == "dots"), ("_bar", self._want == "bar")):
            old = getattr(self, name)
            setattr(self, name, old + ((1.0 if there else 0.0) - old) * 0.22)
        self._width += ((94.0 if self._want == "bar" else 74.0) - self._width) * 0.2
        for i in range(BARS):
            wave = 0.55 + 0.45 * math.sin(now * (9 + 1.7 * (i % 4)) + i * 1.9)          # so that it doesn't move as one block
            aim = level * SHAPE[i] * wave
            self._heights[i] += (aim - self._heights[i]) * (0.45 if aim > self._heights[i] else 0.16)
        if now - self._on_top > 1.0:                     # another window that is always on top may have come over it
            self._on_top = now
            self.raise_()
        if not self._want and self._dots < 0.02 and self._bar < 0.02:
            self._draw.stop()
            self.hide()
            return
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        there = min(1.0, self._dots + self._bar)
        middle, line = WIDTH / 2, HEIGHT / 2 + 4
        pill = QRectF(middle - self._width / 2, line - 19, self._width, 38)
        p.setOpacity(there)
        p.setPen(QPen(QColor(255, 255, 255, 38), 1))
        p.setBrush(QColor(22, 20, 26, 205))              # white dots have to be seen on a white page too
        p.drawRoundedRect(pill, 19, 19)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        if self._dots > 0.01:
            p.setOpacity(self._dots)
            for i in range(3):
                up = hop(time.monotonic() - self._began - i * 0.14) if time.monotonic() - self._began > i * 0.14 else 0.0
                wide = 1 + 0.14 * (1 - min(1.0, up * 6))                  # a little flat on the ground
                p.drawEllipse(QPointF(middle + (i - 1) * 16, line + 5 - 13 * up), 4.2 * wide, 4.2 / wide)
        if self._bar > 0.01:
            p.setOpacity(self._bar)
            for i, height in enumerate(self._heights):
                tall = 4 + 22 * min(1.0, height)
                p.drawRoundedRect(QRectF(middle + (i - BARS // 2) * 7.6 - 1.8, line - tall / 2, 3.6, tall), 1.8, 1.8)
        p.end()


def start():
    global _window
    if _window is None:
        _window = VoiceDots()
    return _window
