"""Today: the day as hour blocks, the checklist and notes beside it, and the planner to talk to."""
import threading
from datetime import datetime, timedelta

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

import plan_actions
import plan_brain
import plan_inbox
import plan_store
import session_manager
import teach
import theme
import today_flow
from qt_ui.day_timeline import DayTimeline
from qt_ui.today_tab import TodayTab

NARROW = 900


def _split(text):
    return [part.strip() for part in text.split(",") if part.strip()]


def free_time(blocks, now):
    """The gaps of 10 minutes or more from now to 11 PM, so free time shows on the day."""
    out, at = [], now.replace(second=0, microsecond=0)
    end = now.replace(hour=23, minute=0, second=0, microsecond=0)
    for b in sorted(blocks, key=lambda x: x["start"]) + [{"start": end, "end": end}]:
        gap = min(b["start"], end) - at
        if gap >= timedelta(minutes=10):
            out.append({"id": f"free-{at:%H%M}", "title": "Free time", "start": at, "end": at + gap,
                        "note": f"{int(gap.total_seconds() // 60)} min", "color": "#9AA0AE", "planned": False})
        at = max(at, b["end"])
    return out


def timeline_blocks(folder, now):
    """What the hour view shows: the planner's blocks, or else today's checklist laid out from now."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    for b in (plan_brain.current_blocks(folder, now) if folder else []):
        extra = ", ".join(b.get("sites", []) + b.get("apps", []))
        note = b.get("todo") or (f"Allowed: {extra}" if extra else "")
        out.append({"id": b["id"], "title": b["title"], "start": b["start"], "end": b["end"], "note": note,
                    "planned": True})
    if out:
        return sorted(out + free_time(out, now), key=lambda b: b["start"])
    items = plan_store.load_day(now.date())["items"]
    flowed = today_flow.flow([dict(i) for i in items if not i["done"]], now.hour * 60 + now.minute, 24 * 60)
    for entry in flowed["blocks"]:
        item = entry["item"]
        out.append({"id": item["id"], "title": item["text"], "note": item.get("why") or "",
                    "start": midnight + timedelta(minutes=min(entry["start"], 1439)),
                    "end": midnight + timedelta(minutes=min(entry["end"], 1439)), "planned": False})
    return out


class PlanTab(QWidget):
    replied = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        colours = theme.current_colours()
        ink, muted, accent = colours["ink"], colours["muted"], colours["accent"]
        self._ink, self._muted = ink, muted
        self._resume = False
        self._shown = None
        self._narrow = False
        self.setStyleSheet(
            f"QPushButton#Segment{{background:transparent;color:{muted};border:none;border-radius:8px;"
            "padding:7px 14px;font-size:14px;font-weight:600;}"
            f"QPushButton#Segment:checked{{background:{theme.darken(accent, 0.2)};color:#FFFFFF;}}"
            f"QPushButton#Primary{{background:{ink};color:#FFFFFF;border:none;border-radius:10px;"
            "padding:9px 18px;font-size:14px;font-weight:700;}"
            "QPushButton#Primary:disabled{background:#8D8AA3;}"
            "QFrame#Chat{background:#F6F6FA;border:none;border-radius:14px;}"
            f"QLineEdit#Entry{{background:#FFFFFF;border:1px solid #DDDFE8;border-radius:10px;padding:8px 10px;"
            f"font-size:14px;color:{ink};}}"
            f"QLineEdit#Entry:focus{{border:1px solid {accent};}}")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel()
        self.title.setStyleSheet(f"font-size:26px;font-weight:700;color:{ink};")
        self.sub = QLabel()
        self.sub.setStyleSheet(f"font-size:14px;color:{muted};")
        titles.addWidget(self.title)
        titles.addWidget(self.sub)
        head.addLayout(titles, 1)
        self.teach_me = QPushButton("Teach me", objectName="Primary")
        self.teach_me.setCursor(Qt.PointingHandCursor)
        self.teach_me.clicked.connect(self._teach)
        head.addWidget(self.teach_me, 0, Qt.AlignVCenter)
        self.plan_day = QPushButton("Plan my day", objectName="Primary")
        self.plan_day.setCursor(Qt.PointingHandCursor)
        self.plan_day.clicked.connect(lambda: self._send(plan_brain.PLAN_PROMPT, shown="Plan my day"))
        head.addWidget(self.plan_day, 0, Qt.AlignVCenter)
        root.addLayout(head)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.segments = QButtonGroup(self)
        for index, label in enumerate(("Schedule", "Checklist", "Notes", "Chat")):
            button = QPushButton(label, objectName="Segment", checkable=True)
            button.setCursor(Qt.PointingHandCursor)
            self.segments.addButton(button, index)
            bar.addWidget(button)
        bar.addStretch(1)
        self.allow = QPushButton("Allowed sites and apps", objectName="Segment")
        self.allow.setVisible(False)
        bar.addWidget(self.allow)
        root.addLayout(bar)

        self.body = QBoxLayout(QBoxLayout.LeftToRight)
        self.body.setSpacing(16)
        root.addLayout(self.body, 1)
        self.views = QStackedWidget()
        self.body.addWidget(self.views, 1)

        self.timeline = DayTimeline()
        self.timeline.clicked.connect(self._block_clicked)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.scroll.setWidget(self.timeline)
        self.timeline.setAutoFillBackground(False)      # setWidget turns it on: dark corners
        self.scroll.viewport().setAutoFillBackground(False)
        self.views.addWidget(self.scroll)
        self.checklist = TodayTab()
        self.views.addWidget(self.checklist)
        brain = QWidget()
        brain_layout = QHBoxLayout(brain)
        brain_layout.setContentsMargins(0, 0, 0, 0)
        self.names = QListWidget()
        self.names.setMaximumWidth(200)
        self.names.currentTextChanged.connect(self._show_note)
        brain_layout.addWidget(self.names)
        self.note = QPlainTextEdit(readOnly=True)
        brain_layout.addWidget(self.note)
        self.views.addWidget(brain)

        self.chat = QFrame(objectName="Chat")
        chat_layout = QVBoxLayout(self.chat)
        chat_layout.setContentsMargins(12, 12, 12, 12)
        self.log_area = QScrollArea()
        self.log_area.setWidgetResizable(True)
        self.log_area.setFrameShape(QFrame.NoFrame)
        self.log_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.log_area.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        holder = QWidget()
        holder.setStyleSheet("background:transparent;")
        self.messages = QVBoxLayout(holder)
        self.messages.setContentsMargins(0, 0, 0, 0)
        self.messages.setSpacing(8)
        self.messages.addStretch(1)
        self.log_area.setWidget(holder)
        bar_range = self.log_area.verticalScrollBar()
        bar_range.rangeChanged.connect(lambda _low, high: bar_range.setValue(high))
        chat_layout.addWidget(self.log_area, 1)
        self.typing = QLabel()
        self.typing.setStyleSheet(f"font-size:14px;color:{muted};background:transparent;")
        self.typing.hide()
        chat_layout.addWidget(self.typing)
        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="Ask Claude", objectName="Entry")
        self.entry.returnPressed.connect(self._send_typed)
        row.addWidget(self.entry)
        self.send = QPushButton("Send", objectName="Primary")
        self.send.clicked.connect(self._send_typed)
        row.addWidget(self.send)
        chat_layout.addLayout(row)
        self.body.addWidget(self.chat)
        self._say("Ask me to plan your day, add things, start or end a session, or change anything on the board.")

        self.allow.clicked.connect(self._choose_allowed)
        self.segments.idClicked.connect(self._show_view)
        self.segments.button(0).setChecked(True)
        self.replied.connect(self._on_reply)
        self._dots = 0
        self._typing_timer = QTimer(self)
        self._typing_timer.timeout.connect(self._animate_typing)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(15000)
        self._arrange()
        self.refresh()

    # --- layout ---

    def _show_view(self, index):
        if index < 3:
            self.views.setCurrentIndex(index)
        self._arrange()

    def _arrange(self):
        """The chat sits beside the day; on a narrow window it is its own segment."""
        chat_button = self.segments.button(3)
        chat_button.setVisible(self._narrow)
        if not self._narrow and chat_button.isChecked():
            self.segments.button(self.views.currentIndex()).setChecked(True)
        only_chat = self._narrow and chat_button.isChecked()
        self.views.setVisible(not only_chat)
        self.chat.setVisible(not self._narrow or only_chat)
        if self._narrow:
            self.chat.setMinimumWidth(0)
            self.chat.setMaximumWidth(16777215)
        else:
            self.chat.setFixedWidth(340)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = event.size().width() < NARROW
        if narrow != self._narrow:
            self._narrow = narrow
            self._arrange()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        QTimer.singleShot(0, self._scroll_to_now)

    def _scroll_to_now(self):
        self.scroll.verticalScrollBar().setValue(max(0, int(self.timeline.y_of(datetime.now())) - 90))

    # --- data ---

    def refresh(self):
        now = datetime.now()
        folder = plan_inbox.plan_folder()
        blocks = timeline_blocks(folder, now)
        names = plan_brain.notes(folder) if folder else []
        self.title.setText(f"Today, {now:%A} {now.day}")
        ahead = next((b for b in blocks if b["end"] > now), None)
        if ahead is None:
            self.sub.setText("Nothing planned. Press Plan my day." if folder else
                             "The planner folder is not set up on this computer.")
        else:
            verb = "Now" if ahead["start"] <= now else "Next"
            self.sub.setText(f"{verb}: {ahead['title']}")
        self.timeline.set_blocks(blocks)
        self.allow.setVisible(any(b["planned"] for b in blocks) and self.views.currentIndex() == 0)
        if names != self._shown:
            self._shown = names
            current = self.names.currentItem().text() if self.names.currentItem() else None
            self.names.clear()
            self.names.addItems(names)
            if current in names:
                self.names.setCurrentRow(names.index(current))

    def _teach(self):
        """The block on now (or next) in a fresh Claude chat; with no plan, asks what."""
        folder = plan_inbox.plan_folder()
        now = datetime.now()
        block = next((b for b in (plan_brain.current_blocks(folder, now) if folder else []) if b["end"] > now), None)
        topic, ok = QInputDialog.getText(self, "Teach me", "Teach me what?",
                                         text=f"{block['title']}. {block.get('todo', '')}" if block else "")
        if ok and topic.strip():
            teach.open_chat(topic)

    def _show_note(self, name):
        folder = plan_inbox.plan_folder()
        self.note.setPlainText(plan_brain.read_note(folder, name) if folder and name else "")

    def _block_clicked(self, block_id):
        if block_id.startswith("free-"):
            return
        folder = plan_inbox.plan_folder()
        if folder and any(str(b["id"]) == block_id for b in plan_brain.current_blocks(folder)):
            self._edit_allowed(block_id)
        else:
            self.segments.button(1).setChecked(True)
            self._show_view(1)

    def _choose_allowed(self):
        folder = plan_inbox.plan_folder()
        blocks = plan_brain.current_blocks(folder) if folder else []
        labels = [f"{b['start']:%H:%M}  {b['title']}" for b in blocks]
        if labels:
            choice, ok = QInputDialog.getItem(self, "Allowed sites and apps", "Block", labels, 0, False)
            if ok:
                self._edit_allowed(str(blocks[labels.index(choice)]["id"]))

    def _edit_allowed(self, block_id):
        folder = plan_inbox.plan_folder()
        blocks = plan_brain.current_blocks(folder)
        block = next((b for b in blocks if str(b["id"]) == block_id), None)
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

    # --- chat ---

    def _say(self, text, mine=False, done=False):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fill, ink = ((self._ink, "#FFFFFF") if mine else ("#E5F4EC", "#14603A") if done else ("#FFFFFF", self._ink))
        label.setStyleSheet(f"background:{fill};color:{ink};border-radius:12px;padding:9px 12px;font-size:14px;")
        self.messages.addWidget(label)

    def _animate_typing(self):
        self._dots = self._dots % 3 + 1
        self.typing.setText("Claude is typing" + "." * self._dots)

    def _busy(self, on):
        self.send.setEnabled(not on)
        self.plan_day.setEnabled(not on)
        self.typing.setVisible(on)
        if on:
            self._dots = 0
            self._animate_typing()
            self._typing_timer.start(400)
        else:
            self._typing_timer.stop()

    def _send_typed(self):
        text = self.entry.text().strip()
        if text and self.send.isEnabled():
            self.entry.clear()
            self._send(text)

    def _send(self, message, shown=None):
        folder = plan_inbox.plan_folder()
        if not self.send.isEnabled():
            return
        if not folder:
            self._say("The planner folder is not set up on this computer.")
            return
        self._say(shown or message, mine=True)
        if self._narrow:
            self.segments.button(3).setChecked(True)
            self._arrange()
        self._busy(True)
        resume = self._resume
        status = session_manager.get_status()
        session = "no session" if not status.get("isActive") else (
            f"a {status.get('lockMode')} session is {'paused' if status.get('isPaused') else 'running'}")

        def work():
            try:
                plan_brain.export_board(folder)
                ok, reply = plan_brain.ask_claude(
                    folder, f"Now: {datetime.now():%A %Y-%m-%d %H:%M}, {session}\n{message}", resume)
            except Exception as e:
                ok, reply = False, f"Something went wrong: {e}"
            self.replied.emit(ok, reply)

        threading.Thread(target=work, daemon=True).start()

    def _confirm(self, question):
        return QMessageBox.question(self, "Claude wants to delete", question) == QMessageBox.Yes

    def _open_page(self, key):
        window = self.window()
        if key in getattr(window, "_pages", {}):
            window._show_tab(key)

    def _on_reply(self, ok, reply):
        self._resume = self._resume or ok
        text, actions = plan_actions.split(reply) if ok else (reply, [])
        if text:
            self._say(text)
        results = plan_actions.execute(actions, confirm=self._confirm, open_page=self._open_page)
        if results:
            self._say("\n".join(results), done=True)
            self.checklist.refresh(force=True)
        self._busy(False)
        self.refresh()
