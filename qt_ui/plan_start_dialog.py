"""The "study block is starting" window: Start, 10 more minutes, or Skip.
Doing nothing lets the countdown finish; plan_inbox.py then starts the block."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

_window = None


class _Prompt(QDialog):
    def __init__(self, title, seconds, can_snooze, on_choice):
        super().__init__(None, Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Study block")
        self._left = seconds
        self._title = title
        layout = QVBoxLayout(self)
        self._label = QLabel()
        layout.addWidget(self._label)
        row = QHBoxLayout()
        choices = [("start", "Start now")]
        if can_snooze:
            choices.append(("snooze", "10 more minutes"))
        choices.append(("skip", "Skip this one"))
        for choice, text in choices:
            button = QPushButton(text)
            button.setAutoDefault(False)   # typing into another window must not answer it
            button.clicked.connect(lambda _=False, c=choice: (on_choice(c), self.close()))
            row.addWidget(button)
        layout.addLayout(row)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._count)
        self._timer.start(1000)
        self._show_left()

    def _show_left(self):
        self._label.setText(f"{self._title}\nStarts in {self._left // 60}:{self._left % 60:02d}.")

    def _count(self):
        self._left = max(0, self._left - 1)
        self._show_left()


def open_prompt(title, seconds, can_snooze, on_choice):
    global _window
    close_prompt()
    _window = _Prompt(title, seconds, can_snooze, on_choice)
    _window.show()
    _window.raise_()


def close_prompt():
    global _window
    if _window is not None:
        _window.close()
        _window = None
