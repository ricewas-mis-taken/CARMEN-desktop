"""A small window saying what the block that just started is for. Closes itself."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout

_window = None
SHOW_MS = 10_000


def show_popup(title, body):
    global _window
    if _window is not None:
        _window.close()
    _window = QDialog(None, Qt.WindowStaysOnTopHint)
    _window.setWindowTitle(title)
    _window.setAttribute(Qt.WA_ShowWithoutActivating)
    label = QLabel(body)
    label.setWordWrap(True)
    label.setMinimumWidth(320)
    QVBoxLayout(_window).addWidget(label)
    QTimer.singleShot(SHOW_MS, _window.close)
    _window.show()
