"""Pausing from the menu-bar card, with the same questions the popups ask, answered right inside the card.

Running: Pause (asked what it was when you resume), or one tap on a reason. A long break asks how long and
"checking something" asks what. Paused with no reason yet: "What was that pause?" sits above Resume."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

import pause_budget
import session_manager
from qt_ui import pause_reason
from qt_ui.ui_kit import INK, MUTED

_CHIP = (f"QPushButton{{background:#F4F5F8;color:{INK};border:1.5px solid transparent;border-radius:12px;"
         "padding:7px 8px;font-size:12px;font-weight:600;}QPushButton:hover{background:#E7E3FB;}"
         "QPushButton:checked{background:#E7E3FB;border-color:#8B7BE8;}")
_REASONS = (("break", "Break"), ("long_break", "Long break"), ("interrupted", "Interrupted"),
            ("stuck", "Stuck"), ("checking", "Checking something"))
_AFTER = (("break", "Break"), ("interrupted", "Interrupted"), ("stuck", "Stuck"), ("checking", "Checking"))
_MINUTES = (15, 30, 60, 90)


def unlabelled_pause(status):
    """The marker of the open pause that has no reason yet (plain "Pause"), or None."""
    if not status.get("isActive") or not status.get("isPaused"):
        return None
    marker = next((m for m in reversed(status.get("violationLog") or []) if m.get("kind") in ("pause", "resume")), None)
    if marker and marker.get("kind") == "pause" and marker.get("pauseReason") == "later":
        return marker
    return None


def _chip(text, on_click, checkable=False):
    button = QPushButton(text)
    button.setCursor(Qt.PointingHandCursor)
    button.setCheckable(checkable)
    button.setStyleSheet(_CHIP)
    button.clicked.connect(lambda _=False: on_click())
    return button


def _grid(buttons, columns):
    holder = QWidget()
    grid = QGridLayout(holder)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(6)
    for index, button in enumerate(buttons):
        grid.addWidget(button, index // columns, index % columns)
    return holder


def _hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(f"font-size:12px;color:{MUTED};")
    return label


class PauseSection(QWidget):
    changed = Signal()          # the session was paused, labelled or resumed, or the section changed height
    wants_typing = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._before = QWidget()
        before = QVBoxLayout(self._before)
        before.setContentsMargins(0, 0, 0, 0)
        before.setSpacing(6)
        before.addWidget(_hint("Or say why now"))
        self.reasons = {k: _chip(text, lambda k=k: self.tap(k), k in ("long_break", "checking")) for k, text in _REASONS}
        before.addWidget(_grid(list(self.reasons.values()), 2))
        self.minutes = {m: _chip(f"{m} min", lambda m=m: self.pause("long_break", minutes=m)) for m in _MINUTES}
        self._minutes_row = _grid(list(self.minutes.values()), 4)
        before.addWidget(self._minutes_row)
        self._note_row = QWidget()
        row = QHBoxLayout(self._note_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.note = QLineEdit()
        self.note.setMaxLength(200)
        self.note.setPlaceholderText("What are you checking?")
        self.note.setStyleSheet(f"QLineEdit{{background:#FFFFFF;color:{INK};border:1px solid #E6E9EF;"
                                "border-radius:10px;padding:7px 10px;font-size:12.5px;}")
        self.note.returnPressed.connect(self._check)
        row.addWidget(self.note, 1)
        row.addWidget(_chip("Pause", self._check))
        before.addWidget(self._note_row)
        layout.addWidget(self._before)

        self._after = QWidget()
        after = QVBoxLayout(self._after)
        after.setContentsMargins(0, 0, 0, 0)
        after.setSpacing(6)
        self._question = _hint("What was that pause?")
        after.addWidget(self._question)
        self.answers = {k: _chip(text, lambda k=k: self.answer(k)) for k, text in _AFTER}
        after.addWidget(_grid(list(self.answers.values()), 2))
        layout.addWidget(self._after)

        self._budget = _hint("")
        layout.addWidget(self._budget)
        self.reset()

    def reset(self):
        self._minutes_row.hide()
        self._note_row.hide()
        self.note.clear()
        for key in ("long_break", "checking"):
            self.reasons[key].setChecked(False)

    def tap(self, key):
        if key not in ("long_break", "checking"):
            self.pause(key)
            return
        self._minutes_row.setVisible(key == "long_break")
        self._note_row.setVisible(key == "checking")
        for k in ("long_break", "checking"):
            self.reasons[k].setChecked(k == key)
        if key == "checking":
            self.wants_typing.emit()
            self.note.setFocus()
        self.changed.emit()

    def _check(self):
        if self.note.text().strip():                 # checking needs a word on what
            self.pause("checking", note=self.note.text().strip())

    def pause(self, key, note=None, minutes=None):
        session_manager.pause_session(key, note, minutes)
        self.reset()
        self.changed.emit()

    def answer(self, key):
        """Says what the open pause was, then resumes."""
        marker = unlabelled_pause(session_manager.get_status())
        if marker is not None:
            session_manager.label_pause(marker["timestamp"], key)
        session_manager.resume_session()
        self.changed.emit()

    def refresh(self, status):
        running = bool(status.get("isActive")) and not status.get("isPaused") and not status.get("isBreak")
        asking = unlabelled_pause(status) is not None
        self._before.setVisible(running)
        self._after.setVisible(asking)
        note, colour = "", MUTED
        if status.get("isActive") and pause_budget.live(status):
            found = pause_reason.budget_note(status)         # (text, colour)
            if found:
                note, colour = found
        self._budget.setStyleSheet(f"font-size:12px;color:{colour};")
        self._budget.setText(note)
        self._budget.setVisible(bool(note))
