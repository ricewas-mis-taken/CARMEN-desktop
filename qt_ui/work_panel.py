"""The list Claude works through, on the left of the screen. It slides in when he asks for several things, each one gets its
circle, a turning arc while it is being done and a tick when it is, and it leaves by itself once he has seen it finished."""
import math
import time

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

import hands
import work_list

WIDTH, MARGIN, PAD = 316, 22, 20
CARD, EDGE, INK, SOFT, FAINT = "#FAF9F5", "#E3E0D5", "#1F1E1D", "#5E5B53", "#77736A"
CLAY, FAIL = "#C6613F", "#A33A2A"
LINGER = 9                       # seconds it stays when everything is done
_window = None


def _ease(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


class WorkPanel(QWidget):
    linger = None            # seconds, when not the usual

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Claude is working")
        self.setMouseTracking(True)
        self.setFixedWidth(WIDTH)
        self._items, self._since, self._seen = [], {}, {}        # when each thing got its state, when it first appeared
        self._bar, self._over_button = 0.0, False
        self._finished = None
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(320)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    # --- what it shows ---

    def refresh(self):
        now, items = time.monotonic(), self._read()
        if not items:
            return self._leave()
        if [i["text"] for i in items][:1] != [i["text"] for i in self._items][:1]:
            self._since, self._seen = {}, {}
        for n, item in enumerate(items):
            old = self._items[n]["state"] if n < len(self._items) else None
            if item["state"] != old or n not in self._since:
                self._since[n] = now
            self._seen.setdefault(n, now + 0.06 * max(0, n - len(self._items)))
        self._items = items
        open_ = any(i["state"] in ("waiting", "doing") for i in items)
        self._finished = None if open_ else self._finished or now
        self._fit()
        if not self.isVisible():
            self._come()
        self._timer.start()
        self.update()

    # what another card of this kind changes
    def _read(self):
        return work_list.items()

    def _halt(self):
        hands.stop()

    def _heading(self):
        if self._finished and all(i["state"] == "done" for i in self._items):
            return "All done"
        return "Finished" if self._finished else "Working on it"

    def _font(self, size, bold=False):
        font = self.font()
        font.setPixelSize(size)
        font.setWeight(font.Weight.DemiBold if bold else font.Weight.Normal)
        return font

    def _rows(self):
        """[(item, top, height of its words, its second line)] below the header."""
        out, top = [], 74
        words, small = QFontMetrics(self._font(14)), QFontMetrics(self._font(14))
        room = WIDTH - 2 * PAD - 32
        for item in self._items:
            height = words.boundingRect(0, 0, room, 1000, Qt.TextWordWrap, item["text"]).height()
            second = self._second(item)
            extra = min(small.boundingRect(0, 0, room, 1000, Qt.TextWordWrap, second).height(), 2 * small.lineSpacing()) + 2 if second else 0
            out.append((item, top, height, second, extra))
            top += height + extra + 13
        return out, top

    @staticmethod
    def _second(item):
        if item["state"] == "doing" and hands.doing:
            return hands.doing.replace("Claude is ", "").capitalize()
        if item["state"] in ("done", "failed"):
            note = item["note"]
            return "" if item["state"] == "done" and note.lower().startswith(("added", "moved", "took", "finished", "opened", "playing")) else note
        return "Not done" if item["state"] == "left" else ""

    def _fit(self):
        _rows, bottom = self._rows()
        area = QGuiApplication.primaryScreen().availableGeometry()
        height = min(bottom + 8, area.height() - 2 * MARGIN)
        if height != self.height():
            middle = area.top() + (area.height() - height) // 2
            self.setFixedHeight(height)
            if self.isVisible() and self._slide.state() != QPropertyAnimation.Running:
                self.move(self.x(), middle)

    def _place(self, shown):
        area = QGuiApplication.primaryScreen().availableGeometry()
        return QPoint(area.left() + (MARGIN if shown else -WIDTH), area.top() + (area.height() - self.height()) // 2)

    def _come(self):
        self._bar = 0.0
        self.move(self._place(False))
        self.show()
        self._slide.stop()
        self._slide.setStartValue(self._place(False))
        self._slide.setEndValue(self._place(True))
        self._slide.start()

    def _leave(self):
        if not self.isVisible() or self._slide.endValue() == self._place(False):
            return
        self._slide.stop()
        self._slide.setStartValue(self.pos())
        self._slide.setEndValue(self._place(False))
        self._slide.finished.connect(self._gone)
        self._slide.start()

    def _gone(self):
        self._slide.finished.disconnect(self._gone)
        self.hide()
        self._timer.stop()
        self._finished = None

    def _tick(self):
        done = sum(i["state"] in ("done", "failed", "left") for i in self._items) / max(1, len(self._items))
        self._bar += (done - self._bar) * 0.16
        if self._finished and time.monotonic() - self._finished > (self.linger or LINGER) and not self.underMouse():
            self._leave()
        self._fit()
        self.update()

    # --- drawing ---

    def _button(self):
        return QRectF(WIDTH - PAD - 54, 17, 54, 26)

    def paintEvent(self, _event):
        now, p = time.monotonic(), QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        card = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(EDGE), 1))
        p.setBrush(QColor(CARD))
        p.drawRoundedRect(card, 16, 16)
        finished = [i for i in self._items if i["state"] in ("done", "failed", "left")]
        p.setPen(QColor(INK))
        p.setFont(self._font(16, True))
        p.drawText(QRectF(PAD, 16, 190, 28), Qt.AlignVCenter, self._heading())
        p.setFont(self._font(14))
        p.setPen(QColor(INK if self._over_button else SOFT))
        p.drawText(self._button(), Qt.AlignRight | Qt.AlignVCenter, "Close" if self._finished else "Stop")
        track = QRectF(PAD, 53, WIDTH - 2 * PAD - 48, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(EDGE))
        p.drawRoundedRect(track, 2, 2)
        if self._bar > 0.01:
            p.setBrush(QColor(CLAY))
            p.drawRoundedRect(QRectF(track.x(), track.y(), max(4.0, track.width() * self._bar), 4), 2, 2)
        p.setPen(QColor(SOFT))
        p.drawText(QRectF(WIDTH - PAD - 44, 45, 44, 20), Qt.AlignRight | Qt.AlignVCenter, f"{len(finished)} of {len(self._items)}")
        rows, _bottom = self._rows()
        for n, (item, top, height, second, extra) in enumerate(rows):
            came = _ease((now - self._seen.get(n, now)) / 0.3)
            p.save()
            p.setOpacity(came)
            p.translate(-10 * (1 - came), 0)
            self._circle(p, QPointF(PAD + 9, top + 9.5), item["state"], now - self._since.get(n, now), now)
            done = item["state"] in ("done", "left")
            p.setFont(self._font(14, item["state"] == "doing"))
            p.setPen(QColor(FAINT if done else INK if item["state"] != "waiting" else SOFT))
            words = QRectF(PAD + 32, top, WIDTH - 2 * PAD - 32, height + 2)
            p.drawText(words, Qt.TextWordWrap, item["text"])
            if second:
                p.setFont(self._font(14))
                p.setPen(QColor(FAIL if item["state"] == "failed" else FAINT))
                p.drawText(QRectF(words.x(), top + height + 2, words.width(), extra), Qt.TextWordWrap, second)
            p.restore()
        p.end()

    @staticmethod
    def _circle(p, at, state, age, now):
        box = QRectF(at.x() - 8.5, at.y() - 8.5, 17, 17)
        if state == "waiting":
            p.setPen(QPen(QColor("#C9C5B8"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(box)
        elif state == "doing":
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#EBDCD3"), 2))
            p.drawEllipse(box)
            pen = QPen(QColor(CLAY), 2)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(box, int(-now * 300 % 360 * 16), int((95 + 45 * math.sin(now * 2.4)) * 16))
        else:
            grown = _ease(age / 0.22)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor({"done": CLAY, "failed": FAIL}.get(state, "#B9B5A8")))
            p.drawEllipse(at, 8.5 * grown, 8.5 * grown)
            drawn = _ease((age - 0.12) / 0.25)
            pen = QPen(QColor("#FFFFFF"), 1.9)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            if state == "done" and drawn > 0:
                a, b, c = QPointF(at.x() - 3.8, at.y() + 0.3), QPointF(at.x() - 1.1, at.y() + 3), QPointF(at.x() + 4, at.y() - 2.8)
                path = QPainterPath(a)
                first = min(1.0, drawn / 0.4)
                path.lineTo(a + (b - a) * first)
                if drawn > 0.4:
                    path.lineTo(b + (c - b) * ((drawn - 0.4) / 0.6))
                p.drawPath(path)
            elif state == "failed" and drawn > 0:
                p.drawLine(QPointF(at.x() - 3, at.y() - 3), QPointF(at.x() + 3, at.y() + 3))
                p.drawLine(QPointF(at.x() + 3, at.y() - 3), QPointF(at.x() - 3, at.y() + 3))
            elif state == "left":
                p.drawLine(QPointF(at.x() - 3.5, at.y()), QPointF(at.x() + 3.5, at.y()))

    # --- the one button ---

    def mouseMoveEvent(self, event):
        over = self._button().adjusted(-8, -6, 8, 6).contains(event.position())
        if over != self._over_button:
            self._over_button = over
            self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, event):
        if not self._button().adjusted(-8, -6, 8, 6).contains(event.position()):
            return
        if self._finished:
            self._leave()
        else:
            self._halt()


def show():
    global _window
    if _window is None:
        _window = WorkPanel()
    _window.refresh()
