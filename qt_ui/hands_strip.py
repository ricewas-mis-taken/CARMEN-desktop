"""The strip right under the three dots while Claude uses a window or directs his chats: one line of what, and Stop.
Esc twice stops it too."""
import sys
import time

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

import hands
import mission
import voice

BOTTOM = 14                      # from the bottom of the screen; the dots sit just above
WORDS = 520                      # a longer line is cut with an ellipsis
_window = None


class HandsStrip(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("HandsStrip")
        self.setStyleSheet("QLabel{color:#FFFFFF;font-size:15px;font-weight:600;}"
                           "QPushButton{background:rgba(255,255,255,34);color:#FFFFFF;border:none;border-radius:12px;padding:5px 16px;"
                           "font-size:14px;font-weight:700;}")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 7, 8, 7)
        row.setSpacing(16)
        self.label = QLabel()
        row.addWidget(self.label)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self._stop)
        row.addWidget(self.stop)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._keys, self._esc, self._held = QTimer(self), 0.0, False
        self._screen = None
        self._keys.timeout.connect(self._escape)

    def paintEvent(self, _event):
        p = QPainter(self)                       # a see-through window paints no stylesheet background of its own
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(255, 255, 255, 38), 1))       # the same pill as the dots above it
        p.setBrush(QColor(22, 20, 26, 205))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), self.height() / 2, self.height() / 2)
        p.end()

    def _escape(self):
        if sys.platform != "win32":
            return
        import ctypes
        self.escape(bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000), time.monotonic())

    def escape(self, down, now):
        """Two presses within a second."""
        if down and not self._held:
            if now - self._esc < 1:
                self._stop()
            self._esc = now
        self._held = down

    def _stop(self):
        if voice.speaking():
            voice.cut_off()
            if not (hands.doing or mission.doing):
                return
        if mission.doing:
            mission.stop()
        if hands.doing or not mission.doing:
            hands.stop()
        self.label.setText("Stopping")

    def refresh(self):
        line = hands.doing or mission.doing or ""
        self.label.setVisible(bool(line))                # while it only talks, the waves say so: just Stop here
        if not line and not voice.speaking():
            self._timer.stop()
            self._keys.stop()
            self.hide()
            return
        if not (hands.doing and hands._stop.is_set()):
            self.label.setText(self.label.fontMetrics().elidedText(" ".join(line.split()), Qt.ElideRight, WORDS))
        self.adjustSize()
        if not self.isVisible() or self._screen is None:          # where the dots came up, and it stays there
            self._screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        area = self._screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.bottom() - self.height() - BOTTOM)


def show():
    global _window
    if _window is None:
        _window = HandsStrip()
    if not (mission.doing or voice.speaking()):
        hands.doing = hands.doing or "Claude is on it"
    _window.stop.setEnabled(True)
    _window.refresh()
    _window.show()
    _window._timer.start(300)
    _window._keys.start(30)
