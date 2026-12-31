"""Plan: today hour by hour, a chat with the planner, and the brain notes."""
import threading
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QTabWidget,
                               QVBoxLayout, QWidget)

import plan_brain
import plan_inbox


def _split(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def hour_rows(blocks):
    """[(text, block or None)] for each hour from the first of the day's blocks to the last."""
    if not blocks:
        return [("Nothing planned today. Press Plan my day.", None)]
    rows = []
    for hour in range(blocks[0]["start"].hour, max(b["end"].hour for b in blocks) + 1):
        here = [b for b in blocks if b["start"].hour == hour]
        if not here:
            busy = any(b["start"].hour < hour and (b["end"].hour, b["end"].minute) > (hour, 0) for b in blocks)
            rows.append((f"{hour:02d}:00  {'  (continues)' if busy else ''}", None))
        for b in here:
            extra = ", ".join(b.get("sites", []) + b.get("apps", []))
            text = f"{b['start']:%H:%M}-{b['end']:%H:%M}  {b['title']}"
            if b.get("todo"):
                text += f"\n      {b['todo']}"
            if extra:
                text += f"\n      Allowed: {extra}"
            rows.append((text, b))
    return rows


class PlanTab(QWidget):
    replied = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._resume = False
        self._shown = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Plan"))
        views = QTabWidget()
        layout.addWidget(views)

        day = QWidget()
        day_layout = QVBoxLayout(day)
        self.hours = QListWidget()
        self.hours.setWordWrap(True)
        self.hours.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        day_layout.addWidget(self.hours)
        allow = QPushButton("Allow sites and apps for the selected block")
        allow.clicked.connect(self._edit_allowed)
        day_layout.addWidget(allow)
        views.addTab(day, "Today")

        chat = QWidget()
        chat_layout = QVBoxLayout(chat)
        self.log = QPlainTextEdit(readOnly=True)
        chat_layout.addWidget(self.log)
        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="Tell the planner what changed")
        self.entry.returnPressed.connect(self._send_typed)
        row.addWidget(self.entry)
        self.send = QPushButton("Send")
        self.send.clicked.connect(self._send_typed)
        row.addWidget(self.send)
        self.plan_day = QPushButton("Plan my day")
        self.plan_day.clicked.connect(lambda: self._send(plan_brain.PLAN_PROMPT))
        row.addWidget(self.plan_day)
        chat_layout.addLayout(row)
        views.addTab(chat, "Chat")

        brain = QWidget()
        brain_layout = QHBoxLayout(brain)
        self.names = QListWidget()
        self.names.setMaximumWidth(220)
        self.names.currentTextChanged.connect(self._show_note)
        brain_layout.addWidget(self.names)
        self.note = QPlainTextEdit(readOnly=True)
        brain_layout.addWidget(self.note)
        views.addTab(brain, "Brain")

        self.replied.connect(self._on_reply)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(15000)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        folder = plan_inbox.plan_folder()
        blocks = plan_brain.current_blocks(folder) if folder else []
        rows = hour_rows(blocks) if folder else [("The brain folder is not set up on this computer.", None)]
        names = plan_brain.notes(folder) if folder else []
        if (rows, names) == self._shown:
            return
        self._shown = (rows, names)
        self.hours.clear()
        for text, block in rows:
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, block["id"] if block else None)
            self.hours.addItem(item)
        current = self.names.currentItem().text() if self.names.currentItem() else None
        self.names.clear()
        self.names.addItems(names)
        if current in names:
            self.names.setCurrentRow(names.index(current))

    def _show_note(self, name):
        folder = plan_inbox.plan_folder()
        self.note.setPlainText(plan_brain.read_note(folder, name) if folder and name else "")

    def _edit_allowed(self):
        folder = plan_inbox.plan_folder()
        item = self.hours.currentItem()
        if not folder or not item or not item.data(Qt.UserRole):
            return
        blocks = plan_brain.current_blocks(folder)
        block = next((b for b in blocks if b["id"] == item.data(Qt.UserRole)), None)
        if not block:
            return
        for key, label in (("sites", "Websites allowed (comma separated)"),
                           ("apps", "Apps allowed, like code.exe (comma separated)")):
            text, ok = QInputDialog.getText(self, block["title"], label, text=", ".join(block.get(key, [])))
            if not ok:
                return
            block[key] = _split(text)
        plan_brain.save_plan(folder, blocks)
        self.refresh()

    def _send_typed(self):
        text = self.entry.text().strip()
        if text:
            self.entry.clear()
            self._send(text)

    def _send(self, message):
        folder = plan_inbox.plan_folder()
        if not folder or not self.send.isEnabled():
            return
        self.send.setEnabled(False)
        self.plan_day.setEnabled(False)
        self.log.appendPlainText(f"You: {message}\n")
        resume = self._resume

        def work():
            try:
                plan_brain.export_board(folder)
                ok, reply = plan_brain.ask_claude(folder, f"Now: {datetime.now():%A %Y-%m-%d %H:%M}\n{message}",
                                                  resume)
            except Exception as e:
                ok, reply = False, f"Something went wrong: {e}"
            self.replied.emit(ok, reply)

        threading.Thread(target=work, daemon=True).start()

    def _on_reply(self, ok, reply):
        self._resume = self._resume or ok
        self.log.appendPlainText(f"Claude: {reply}\n")
        self.send.setEnabled(True)
        self.plan_day.setEnabled(True)
        self.refresh()
