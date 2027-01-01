"""Shows him where something is: a ring around it and a few words next to it, over everything, for a few seconds. Clicks go through."""
import math
import time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

SECONDS, ROOM, GAP = 7.0, 46, 12
_window = None


def logical(rect, screens=None):
    """Windows gives real pixels; Qt counts in each screen's own, larger ones, from the same corner."""
    left, top, right, bottom = rect
    for s in screens or QGuiApplication.screens():
        g, k = s.geometry(), s.devicePixelRatio()
        if g.x() <= (left + right) / 2 < g.x() + g.width() * k and g.y() <= (top + bottom) / 2 < g.y() + g.height() * k:
            return QRect(round(g.x() + (left - g.x()) / k), round(g.y() + (top - g.y()) / k), max(1, round((right - left) / k)), max(1, round((bottom - top) / k))), g
    g = QGuiApplication.primaryScreen().geometry()
    return QRect(left, top, max(1, right - left), max(1, bottom - top)), g


class Pointer(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setWindowTitle("Claude points")
        self._text, self._ring, self._label, self._began = "", QRectF(), QRectF(), 0.0
        self._font = QFont(self.font())
        self._font.setPixelSize(18)
        self._font.setBold(True)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)

    def point(self, rect, text=""):
        what, screen = logical(rect)
        self._text = " ".join(str(text or "").split())[:90]
        wide = QFontMetrics(self._font).horizontalAdvance(self._text) + 28 if self._text else 0
        below = what.bottom() + ROOM + GAP + 40 < screen.y() + screen.height()
        box = what.adjusted(-ROOM, -ROOM, ROOM, ROOM)
        if self._text:
            box = box.united(QRect(what.center().x() - wide // 2, what.bottom() + ROOM // 2 if below else what.top() - ROOM // 2 - 40, wide, 40))
        box = box.intersected(screen) if box.intersects(screen) else box
        self.setGeometry(box)
        self._ring = QRectF(what.translated(-box.topLeft())).adjusted(-GAP, -GAP, GAP, GAP)
        x = min(max(0.0, self._ring.center().x() - wide / 2), max(0.0, box.width() - wide))
        self._label = QRectF(x, self._ring.bottom() + 10 if below else self._ring.top() - 48, wide, 38)
        self._began = time.monotonic()
        self.show()
        self.raise_()
        self._timer.start(25)

    def _step(self):
        if time.monotonic() - self._began > SECONDS:
            self._timer.stop()
            self.hide()
        self.update()

    def paintEvent(self, event):
        t = time.monotonic() - self._began
        shown = min(1.0, t / 0.2, max(0.0, (SECONDS - t) / 0.5))
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(shown)
        grow = 5 * (1 + math.sin(t * 5)) / 2
        ring = self._ring.adjusted(-grow, -grow, grow, grow)
        radius = min(18.0, ring.height() / 2)
        for color, width in ((QColor(0, 0, 0, 150), 9), (QColor("#FFD23F"), 5)):
            p.setPen(QPen(color, width))
            p.drawRoundedRect(ring, radius, radius)
        if self._text:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#231B52"))
            p.drawRoundedRect(self._label, 10, 10)
            p.setPen(QColor("#FFFFFF"))
            p.setFont(self._font)
            p.drawText(self._label, Qt.AlignCenter, self._text)
        p.end()


def point(rect, text=""):
    global _window
    if _window is None:
        _window = Pointer()
    _window.point(rect, text)
