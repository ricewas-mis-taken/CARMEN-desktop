"""The requests waiting for his yes or no, on the Plan page."""
import logging
import threading

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import schedule_inbox

logger = logging.getLogger(__name__)


class ScheduleRequests(QFrame):
    answered = Signal(str)       # "" or what went wrong

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("Requests")
        self.setStyleSheet("QFrame#Requests{background:#FFF4D6;border-radius:12px;}"
                           "QLabel{color:#3D2E00;font-size:14px;background:transparent;}")
        self._rows = QVBoxLayout(self)
        self._rows.setContentsMargins(14, 10, 14, 10)
        self._shown = None
        self._error = ""
        self.answered.connect(self._done)
        self.hide()

    def refresh(self):
        waiting = schedule_inbox.waiting()[:4]
        key = ([e["id"] for e in waiting], self._error)
        if key == self._shown:
            return
        self._shown = key
        while self._rows.count():
            item = self._rows.takeAt(0)
            item.widget().deleteLater()
        for entry in waiting:
            row = QFrame()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            label = QLabel(f"{schedule_inbox.who(entry)} asks for {entry['date']} at {entry['start']}, "
                           f"{entry['minutes']} min: {entry.get('what', '')}")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            line.addWidget(label, 1)
            if entry.get("email"):
                mail = QPushButton("Email", objectName="Segment")
                mail.setToolTip(entry["email"])
                mail.setCursor(Qt.PointingHandCursor)
                mail.clicked.connect(lambda _=False, to=entry["email"]: QDesktopServices.openUrl(QUrl(f"mailto:{to}")))
                line.addWidget(mail, 0, Qt.AlignVCenter)
            for text, accept, name in (("Accept", True, "Primary"), ("Decline", False, "Segment")):
                button = QPushButton(text, objectName=name)
                button.setCursor(Qt.PointingHandCursor)
                button.clicked.connect(lambda _=False, i=entry["id"], a=accept, r=row: self._answer(i, a, r))
                line.addWidget(button, 0, Qt.AlignVCenter)
            self._rows.addWidget(row)
        if self._error and waiting:
            self._rows.addWidget(QLabel(self._error))
        self.setVisible(bool(waiting))

    def _answer(self, entry_id, accept, row):
        row.setEnabled(False)

        def send():
            try:
                schedule_inbox.answer(entry_id, accept)
                self.answered.emit("")
            except Exception:
                logger.warning("could not answer a schedule request", exc_info=True)
                self.answered.emit("That did not send. Check the connection and try again.")

        threading.Thread(target=send, daemon=True).start()

    def _done(self, error):
        self._error = error
        self._shown = None
        self.refresh()
