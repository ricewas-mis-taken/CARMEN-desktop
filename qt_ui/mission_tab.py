"""The Mission Control page: one box for the director, then a card for each chat."""
import threading
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

import mission
import theme

_MODES = {"bypassPermissions": "runs without asking", "acceptEdits": "edits without asking", "plan": "planning only", "auto": "auto mode"}


def when(ms, now=None):
    at, now = datetime.fromtimestamp(ms / 1000), now or datetime.now()
    return at.strftime("%H:%M") if at.date() == now.date() else at.strftime("%b %d").replace(" 0", " ")


class MissionTab(QWidget):
    _listed = Signal(list, dict)
    _done = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        colours = theme.current_colours()
        ink, muted = colours["ink"], colours["muted"]
        self.setStyleSheet(
            f"QLabel{{color:{ink};font-size:14px;background:transparent;}}QLabel#Muted{{color:{muted};}}"
            "QFrame#Card{background:#FFFFFF;border:none;border-radius:14px;}"
            f"QLineEdit{{background:#FFFFFF;color:{ink};border:1px solid #D4D6E0;border-radius:9px;padding:8px 10px;font-size:15px;}}"
            f"QPushButton{{background:{ink};color:#FFFFFF;border:none;border-radius:9px;padding:8px 16px;font-size:14px;font-weight:700;}}"
            "QPushButton:disabled{color:#5E5B75;background:#ECEDF3;}"
            "QScrollArea{border:none;background:transparent;}QWidget#Rows{background:transparent;}")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        title = QLabel("Mission Control")
        title.setStyleSheet(f"font-size:28px;font-weight:700;color:{ink};")
        root.addWidget(title)
        self.box, self.go = self._line(root, "Tell the director what you want done across your chats", "Direct")
        self.box.returnPressed.connect(self._direct)
        self.go.clicked.connect(self._direct)
        self.reply = QLabel("")
        self.reply.setWordWrap(True)
        self.reply.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.reply.hide()
        root.addWidget(self.reply)

        area = QScrollArea()
        area.setWidgetResizable(True)
        inner = QWidget()
        inner.setObjectName("Rows")
        self.rows = QVBoxLayout(inner)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(10)
        self.empty = QLabel("Looking for your chats...")
        self.rows.addWidget(self.empty)
        self.rows.addStretch(1)
        area.setWidget(inner)
        root.addWidget(area, 1)

        self.cards, self._busy = {}, False
        self._listed.connect(self.show_chats)
        self._done.connect(self._said)
        self._timer = QTimer(self)
        self._timer.setInterval(30_000)
        self._timer.timeout.connect(self.refresh)

    def _line(self, layout, hint, verb):
        row = QHBoxLayout()
        box = QLineEdit()
        box.setPlaceholderText(hint)
        box.setAccessibleName(hint)
        button = QPushButton(verb)
        row.addWidget(box, 1)
        row.addWidget(button)
        layout.addLayout(row)
        return box, button

    def showEvent(self, event):
        super().showEvent(event)
        self._timer.start()
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._timer.stop()

    def refresh(self):
        if self._busy:
            return
        self._busy = True

        def look():
            rows, lines = [], {}
            try:
                rows = mission.chats()
                self._listed.emit(rows, {})              # names and states at once, the summaries when they are ready
                lines = mission.blurbs(rows)
            finally:
                self._busy = False
                self._listed.emit(rows, lines)
        threading.Thread(target=look, daemon=True, name="mission-look").start()

    def show_chats(self, rows, lines):
        self.empty.setVisible(not rows)
        if not rows:
            self.empty.setText("No Claude Code chats found on this computer.")
        for key in [k for k in self.cards if k not in {c["id"] for c in rows}]:
            self.cards.pop(key)["frame"].deleteLater()
        for place, chat in enumerate(rows):
            card = self.cards.get(chat["id"]) or self._card(chat["id"])
            card["chat"] = chat
            card["name"].setText(chat["title"])
            card["state"].setText(", ".join(filter(None, [chat["status"].capitalize(), _MODES.get(chat["mode"], ""), when(chat["at"])])))
            if lines.get(chat["id"]):
                card["line"].setText(lines[chat["id"]])
            if self.rows.indexOf(card["frame"]) != place + 1:
                self.rows.insertWidget(place + 1, card["frame"])

    def _card(self, key):
        frame = QFrame()
        frame.setObjectName("Card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)
        name, state, line = QLabel(), QLabel(), QLabel()
        name.setStyleSheet("font-size:16px;font-weight:700;")
        state.setObjectName("Muted")
        for label in (name, state, line):
            label.setWordWrap(True)
            layout.addWidget(label)
        box, button = self._line(layout, "Tell this chat", "Send")
        card = {"frame": frame, "name": name, "state": state, "line": line, "box": box, "button": button}
        box.returnPressed.connect(lambda: self._tell(key))
        button.clicked.connect(lambda: self._tell(key))
        self.cards[key] = card
        return card

    def _run(self, work):
        self.reply.setText("Working on it...")
        self.reply.show()
        self.go.setEnabled(False)

        def go():
            try:
                text = work()
            except Exception as e:
                text = f"Couldn't: {e}"
            self._done.emit(text)
        threading.Thread(target=go, daemon=True, name="mission-send").start()

    def _said(self, text):
        self.reply.setText(text)
        self.go.setEnabled(True)
        self.refresh()

    def _confirm(self, question):
        import assistant
        return assistant.ask_him(question)

    def _direct(self):
        order = self.box.text().strip()
        if order and self.go.isEnabled():
            self.box.clear()
            self._run(lambda: mission.direct(order, confirm=self._confirm))

    def _tell(self, key):
        card = self.cards[key]
        text = card["box"].text().strip()
        if text:
            card["box"].clear()
            chat = card["chat"]
            self._run(lambda: mission.tell(chat, text, confirm=self._confirm))
