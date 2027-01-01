"""The strip at the top of the screen while Claude uses a window: what it is using, and Stop. Esc twice stops it too."""
import sys
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

import hands

_window = None


class HandsStrip(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_StyledBackground)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setObjectName("HandsStrip")
        self.setStyleSheet("#HandsStrip{background:#231B52;border-radius:12px;}QLabel{color:#FFFFFF;font-size:15px;font-weight:600;}"
                           "QPushButton{background:#FFFFFF;color:#231B52;border:none;border-radius:8px;padding:6px 16px;"
                           "font-size:14px;font-weight:700;}")
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 10, 12, 10)
        row.setSpacing(16)
        self.label = QLabel()
        row.addWidget(self.label)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self._stop)
        row.addWidget(self.stop)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._keys, self._esc, self._held = QTimer(self), 0.0, False
        self._keys.timeout.connect(self._escape)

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
        hands.stop()
        self.label.setText("Stopping")

    def refresh(self):
        if not hands.doing:
            self._timer.stop()
            self._keys.stop()
            self.hide()
            return
        if not hands._stop.is_set():
            self.label.setText(hands.doing)
        self.adjustSize()
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + 12)


def show():
    global _window
    if _window is None:
        _window = HandsStrip()
    hands.doing = hands.doing or "Claude is on it"
    _window.stop.setEnabled(True)
    _window.refresh()
    _window.show()
    _window._timer.start(300)
    _window._keys.start(30)
