"""The notes as a graph: a dot per note, a line per [[link]]. Drag dots or the background, wheel to zoom,
press a dot to read it."""
import math
import os
import random

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from qt_ui import motion


class NoteGraph(QWidget):
    opened = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.names, self.links = [], []
        self.pos, self._speed, self._near = [], [], []
        self.zoom, self.pan = 1.0, QPointF(0, 0)
        self._hover = self._picked = self._held = None
        self._press = self._last = None
        self._moved = False
        self._heat = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self.setMouseTracking(True)
        self.setMinimumSize(280, 280)

    def set_graph(self, names, links):
        if names == self.names and links == self.links:
            return
        old = dict(zip(self.names, self.pos))
        rng = random.Random(len(names))
        self.names, self.links = list(names), list(links)
        self.pos = [old.get(n) or [rng.uniform(-220, 220), rng.uniform(-160, 160)] for n in self.names]
        self._speed = [[0.0, 0.0] for _ in self.names]
        self._near = [set() for _ in self.names]
        for a, b in self.links:
            self._near[a].add(b)
            self._near[b].add(a)
        self._hover = self._picked = self._held = None
        self._heat = 1.0
        for _ in range(250):               # arrive already laid out
            self._step()
        self._heat = 0.3 if motion.enabled() else 0.0
        if self._heat:
            self._timer.start(30)
        self.update()

    def _step(self):
        count = len(self.pos)
        for i in range(count):
            x, y = self.pos[i]
            fx, fy = -x * 0.012, -y * 0.018            # gravity: unlinked notes stay in view
            for j in range(count):
                if i == j:
                    continue
                dx, dy = x - self.pos[j][0], y - self.pos[j][1]
                d2 = dx * dx + dy * dy or 1.0
                push = 5200 / d2
                fx, fy = fx + dx * push / math.sqrt(d2) * 4, fy + dy * push / math.sqrt(d2) * 4
            for j in self._near[i]:
                fx += (self.pos[j][0] - x) * 0.02
                fy += (self.pos[j][1] - y) * 0.02
            self._speed[i] = [(self._speed[i][0] + fx) * 0.6, (self._speed[i][1] + fy) * 0.6]
        for i in range(count):
            if i != self._held:
                for axis in (0, 1):
                    self.pos[i][axis] += max(-18, min(18, self._speed[i][axis])) * self._heat
        self._heat *= 0.985

    def _tick(self):
        if not self.isVisible():
            return
        self._step()
        self.update()
        if self._heat < 0.03 and self._held is None:
            self._timer.stop()

    def _fit(self):
        if not self.pos:
            return 1.0
        half_w = max(abs(p[0]) for p in self.pos) + 90
        half_h = max(abs(p[1]) for p in self.pos) + 50
        return min(1.6, self.width() / 2 / half_w, self.height() / 2 / half_h)

    def on_screen(self, i):
        scale = self._fit() * self.zoom if self._held is None else self._scale
        return QPointF(self.width() / 2 + self.pan.x() + self.pos[i][0] * scale,
                       self.height() / 2 + self.pan.y() + self.pos[i][1] * scale)

    def radius(self, i):
        return 7 + min(12, 2.2 * len(self._near[i]))

    def _at(self, point):
        for i in range(len(self.names)):
            d = self.on_screen(i) - point
            if math.hypot(d.x(), d.y()) <= self.radius(i) + 5:
                return i
        return None

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1E1E24"))
        p.drawRoundedRect(QRectF(self.rect()), 14, 14)
        font = QFont(self.font())
        font.setPixelSize(14)
        p.setFont(font)
        focus = self._hover if self._hover is not None else self._picked
        lit = set() if focus is None else {focus} | self._near[focus]
        points = [self.on_screen(i) for i in range(len(self.names))]
        for a, b in self.links:
            on = focus in (a, b)
            p.setPen(QPen(QColor("#A68BFF" if on else "#4A4A57"), 2 if on else 1))
            p.drawLine(points[a], points[b])
        busiest = sorted(range(len(self.names)), key=lambda i: -len(self._near[i]))[:6]
        for i, point in enumerate(points):
            dim = bool(lit) and i not in lit
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#A68BFF" if i in lit else "#4A4A57" if dim else "#B9B9C6"))
            p.drawEllipse(point, self.radius(i), self.radius(i))
            if i in lit or (not lit and (i in busiest or len(self.names) <= 40)):
                p.setPen(QColor("#FFFFFF" if i in lit else "#D6D6E0"))
                p.drawText(QRectF(point.x() - 130, point.y() + self.radius(i) + 2, 260, 20), Qt.AlignCenter,
                           os.path.splitext(self.names[i])[0])

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self._press = self._last = event.position()
        self._moved = False
        self._scale = self._fit() * self.zoom       # frozen while a dot is held, so it follows the mouse
        self._held = self._at(event.position())

    def mouseMoveEvent(self, event):
        point = event.position()
        if self._press is None:
            hover = self._at(point)
            if hover != self._hover:
                self._hover = hover
                self.setCursor(Qt.PointingHandCursor if hover is not None else Qt.ArrowCursor)
                self.update()
            return
        if not self._moved and (point - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._moved = True
        delta = point - self._last
        self._last = point
        if self._held is None:
            self.pan += delta
        else:
            self.pos[self._held][0] += delta.x() / self._scale
            self.pos[self._held][1] += delta.y() / self._scale
            if motion.enabled():
                self._heat = max(self._heat, 0.25)
                self._timer.start(30)
        self.update()

    def mouseReleaseEvent(self, event):
        held, moved = self._held, self._moved
        if held is not None:
            zoomed = self._scale / max(0.01, self._fit())
            self.zoom = zoomed          # keep the view where it was, do not jump to refit
        self._held = self._press = None
        if held is not None and not moved:
            self._picked = held
            self.opened.emit(self.names[held])
        self.update()

    def wheelEvent(self, event):
        self.zoom = max(0.4, min(3.0, self.zoom * (1.15 if event.angleDelta().y() > 0 else 1 / 1.15)))
        self.update()
