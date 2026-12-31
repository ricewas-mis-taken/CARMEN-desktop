"""Notifications: the requests from the schedule pages, and what can be done with each.

Waiting ones can be accepted, declined or moved; accepted ones moved or cancelled. Answering emails the
person (the site does that). Declined and finished ones can be cleared from the list."""
import logging
import threading
from datetime import date, datetime

from PySide6.QtCore import QDate, Qt, QTime, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QDateEdit, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSpinBox, QTimeEdit, QVBoxLayout, QWidget)

import schedule_inbox
import theme

logger = logging.getLogger(__name__)
VIEWS = (("pending", "Waiting"), ("accepted", "Accepted"), ("declined", "Declined"))
EMPTY = {"pending": "Nothing is waiting for you.", "accepted": "Nothing accepted is coming up.",
         "declined": "Nothing was declined."}


def listed(status):
    entries = schedule_inbox.waiting() if status == "pending" else schedule_inbox.answered(status)
    return sorted(entries, key=lambda e: (e.get("date", ""), e.get("start", "")))


class NotificationsTab(QWidget):
    answered = Signal(str)       # "" or what went wrong

    def __init__(self, parent=None):
        super().__init__(parent)
        colours = theme.current_colours()
        ink, muted, accent = colours["ink"], colours["muted"], colours["accent"]
        self.setStyleSheet(
            f"QLabel{{color:{ink};font-size:14px;background:transparent;}}"
            f"QPushButton#Segment{{background:transparent;color:{muted};border:none;border-radius:8px;"
            "padding:7px 14px;font-size:14px;font-weight:600;}"
            f"QPushButton#Segment:checked{{background:{theme.darken(accent, 0.2)};color:#FFFFFF;}}"
            f"QPushButton#Act{{background:#FFFFFF;color:{ink};border:1px solid #D4D6E0;border-radius:9px;"
            "padding:7px 14px;font-size:14px;font-weight:600;}"
            f"QPushButton#Primary{{background:{ink};color:#FFFFFF;border:none;border-radius:9px;"
            "padding:8px 16px;font-size:14px;font-weight:700;}"
            "QFrame#Note{background:#FFFFFF;border:none;border-radius:14px;}"
            "QDateEdit,QTimeEdit,QSpinBox{font-size:14px;padding:4px 6px;}")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        title = QLabel("Notifications")
        title.setStyleSheet(f"font-size:28px;font-weight:700;color:{ink};")
        root.addWidget(title)
        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.views = QButtonGroup(self)
        for index, (_status, label) in enumerate(VIEWS):
            button = QPushButton(label, objectName="Segment", checkable=True)
            button.setCursor(Qt.PointingHandCursor)
            self.views.addButton(button, index)
            bar.addWidget(button)
        bar.addStretch(1)
        self.views.button(0).setChecked(True)
        self.views.idClicked.connect(lambda _i: self.refresh())
        root.addLayout(bar)
        self.problem = QLabel()
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet("color:#B3261E;")
        self.problem.hide()
        root.addWidget(self.problem)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        holder = QWidget()
        self._cards = QVBoxLayout(holder)
        self._cards.setContentsMargins(0, 0, 0, 0)
        self._cards.setSpacing(10)
        scroll.setWidget(holder)
        holder.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        root.addWidget(scroll, 1)
        self._shown = None
        self.answered.connect(self._done)
        from PySide6.QtCore import QTimer
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(5000)
        self.refresh()

    def status(self):
        return VIEWS[self.views.checkedId()][0]

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        entries = listed(self.status())
        key = (self.status(), [(e["id"], e["date"], e["start"], e["minutes"], schedule_inbox.placement(e)) for e in entries])
        if key == self._shown:        # a card being edited must not be rebuilt under the cursor
            return
        self._shown = key
        while self._cards.count():
            item = self._cards.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for entry in entries:
            self._cards.addWidget(self._card(entry))
        if not entries:
            self._cards.addWidget(QLabel(EMPTY[self.status()]))
        self._cards.addStretch(1)

    def _button(self, row, text, action, primary=False):
        button = QPushButton(text, objectName="Primary" if primary else "Act")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda _=False: action())
        row.addWidget(button)
        return button

    def _card(self, entry):
        card = QFrame(objectName="Note")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        day = date.fromisoformat(entry["date"])
        clock = datetime.strptime(entry["start"], "%H:%M").strftime("%I:%M %p").lstrip("0")
        head = QLabel(f"{schedule_inbox.who(entry)}: {day:%A, %B} {day.day} at {clock}, {entry['minutes']} min")
        head.setStyleSheet("font-size:16px;font-weight:700;")
        body = QLabel(str(entry.get("what", "")) + (f"\n{entry['email']}" if entry.get("email") else ""))
        body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        for label in (head, body):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            layout.addWidget(label)
        fits = schedule_inbox.placement(entry)
        if self.status() != "declined":
            how = "Runs beside your work." if fits["beside"] else "Gets its own time. Claude moves the work under it."
            fit = QLabel(f"{how} {fits.get('why', '')}".strip())
            fit.setTextFormat(Qt.PlainText)
            fit.setWordWrap(True)
            layout.addWidget(fit)

        editor = QFrame()
        fields = QHBoxLayout(editor)
        fields.setContentsMargins(0, 0, 0, 0)
        when = QDateEdit(QDate.fromString(entry["date"], "yyyy-MM-dd"))
        when.setCalendarPopup(True)
        when.setDisplayFormat("MMM d yyyy")
        start = QTimeEdit(QTime.fromString(entry["start"], "HH:mm"))
        start.setDisplayFormat("h:mm AP")
        length = QSpinBox()
        length.setRange(5, 480)
        length.setValue(int(entry["minutes"]))
        length.setSuffix(" min")
        for widget in (when, start, length):
            fields.addWidget(widget)
        self._button(fields, "Save new time", lambda: self._answer(card, entry["id"], True, {
            "date": when.date().toString("yyyy-MM-dd"), "start": start.time().toString("HH:mm"),
            "minutes": length.value()}), primary=True)
        fields.addStretch(1)
        editor.hide()

        row, more = QHBoxLayout(), QHBoxLayout()       # the answer, then what can be changed about it
        status = self.status()
        if status == "pending":
            self._button(row, "Accept", lambda: self._answer(card, entry["id"], True), primary=True)
            if fits.get("start"):
                better = datetime.strptime(f"{fits['date']} {fits['start']}", "%Y-%m-%d %H:%M")
                at = f"{better:%a} {better.hour % 12 or 12}:{better:%M %p}"
                self._button(row, f"Accept, but {at}", lambda: self._answer(card, entry["id"], True, {
                    "date": fits["date"], "start": fits["start"], "minutes": int(entry["minutes"])}))
            self._button(row, "Decline", lambda: self._answer(card, entry["id"], False))
        if status != "declined":
            self._button(more, "Change time", lambda: editor.setVisible(editor.isHidden()))
        if status != "declined" and entry.get("type", "appointment") == "appointment":
            self._button(more, "Give it its own time" if fits["beside"] else "Run beside my work",
                         lambda: (schedule_inbox.set_beside(entry, not fits["beside"]), self.refresh()))
        if status == "accepted":
            self._button(row, "Delete", lambda: self._answer(card, entry["id"], False))
        if entry.get("email"):
            mail = self._button(more, "Email", lambda: QDesktopServices.openUrl(QUrl(f"mailto:{entry['email']}")))
            mail.setToolTip(entry["email"])
        if status == "declined":
            self._button(row, "Clear", lambda: (schedule_inbox.clear(entry["id"]), self.refresh()))
        for line in (row, more):
            if line.count():
                line.addStretch(1)
                layout.addLayout(line)
        layout.addWidget(editor)
        return card

    def _answer(self, card, entry_id, accept, change=None):
        card.setEnabled(False)
        self.problem.hide()

        def send():
            try:
                schedule_inbox.answer(entry_id, accept, change=change)
                self.answered.emit("")
            except Exception:
                logger.warning("could not answer a schedule request", exc_info=True)
                self.answered.emit("That did not send. Check the connection and try again.")

        threading.Thread(target=send, daemon=True).start()

    def _done(self, error):
        self.problem.setText(error)
        self.problem.setVisible(bool(error))
        self._shown = None
        self.refresh()
