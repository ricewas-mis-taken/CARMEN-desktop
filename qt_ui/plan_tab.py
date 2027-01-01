"""Today: the day as hour blocks, the checklist and notes beside it, and the planner to talk to."""
import os
import re
import threading
from datetime import date, datetime, timedelta

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QMessageBox, QPushButton, QScrollArea, QStackedWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

import assistant
import coach
import lesson_keeper
import plan_actions
import plan_brain
import plan_inbox
import planner_chat
import plan_store
import schedule_inbox
import teach
import theme
import today_flow
import voice
from qt_ui.day_timeline import DayTimeline
from qt_ui.growing_entry import GrowingEntry
from qt_ui.note_graph import NoteGraph
from qt_ui.today_tab import TodayTab

SHOWN = 60              # messages of the chat shown after a restart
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
            out.append({"id": f"free-{at:%H%M}", "title": "Break", "start": at, "end": at + gap,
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
    calls = schedule_inbox.beside(now)
    if out:
        return sorted(out + free_time(out, now) + calls, key=lambda b: b["start"])
    items = plan_store.load_day(now.date())["items"]
    flowed = today_flow.flow([dict(i) for i in items if not i["done"]], now.hour * 60 + now.minute, 24 * 60)
    for entry in flowed["blocks"]:
        item = entry["item"]
        out.append({"id": item["id"], "title": item["text"], "note": item.get("why") or "",
                    "start": midnight + timedelta(minutes=min(entry["start"], 1439)),
                    "end": midnight + timedelta(minutes=min(entry["end"], 1439)), "planned": False})
    return sorted(out + calls, key=lambda b: b["start"])


def day_blocks(folder, day):
    """Another day's plan, with the gaps between its first and last block shown as free time."""
    start = datetime.combine(day, datetime.min.time())
    blocks = [{"id": b["id"], "title": b["title"], "start": b["start"], "end": b["end"], "note": b.get("todo", ""),
               "planned": True} for b in (plan_brain.current_blocks(folder, start) if folder else [])]
    calls = schedule_inbox.beside(start)
    if not blocks:
        return calls
    last = max(b["end"] for b in blocks)
    return sorted(blocks + calls + [f for f in free_time(blocks, blocks[0]["start"]) if f["start"] < last],
                  key=lambda b: b["start"])


class PlanTab(QWidget):
    replied = Signal(bool, str)
    deleted = Signal(str)
    notes_read = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        colours = theme.current_colours()
        ink, muted, accent = colours["ink"], colours["muted"], colours["accent"]
        self._ink, self._muted = ink, muted
        self._shown = None
        self._coach_shown = f"{date.today()}"      # the last coach message in the chat, by its time
        self._day = None         # the other day being looked at; None is today
        self._note_cache = {}
        self._reading = False
        self._chat_open = False
        self._narrow = False
        self.setStyleSheet(
            f"QPushButton#Segment{{background:transparent;color:{muted};border:none;border-radius:8px;"
            "padding:7px 14px;font-size:14px;font-weight:600;}"
            f"QPushButton#Segment:checked{{background:{theme.darken(accent, 0.2)};color:#FFFFFF;}}"
            f"QPushButton#Primary{{background:{ink};color:#FFFFFF;border:none;border-radius:10px;"
            "padding:9px 18px;font-size:14px;font-weight:700;}"
            "QPushButton#Primary:disabled{background:#8D8AA3;}"
            "QFrame#Chat{background:#F6F6FA;border:none;border-radius:14px;}"
            f"QPlainTextEdit#Entry{{background:#FFFFFF;border:1px solid #DDDFE8;border-radius:10px;padding:4px 6px;"
            f"font-size:14px;color:{ink};}}"
            f"QPlainTextEdit#Entry:focus{{border:1px solid {accent};}}")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel()
        self.title.setStyleSheet(f"font-size:28px;font-weight:700;color:{ink};")
        self.title.setWordWrap(True)
        self.sub = QLabel()
        self.sub.setStyleSheet(f"font-size:16px;color:{muted};")
        self.sub.setWordWrap(True)
        titles.addWidget(self.title)
        titles.addWidget(self.sub)
        head.addLayout(titles, 1)
        self.ask = QPushButton("Ask Claude", objectName="Segment", checkable=True)
        self.ask.toggled.connect(self._toggle_chat)
        self.lesson = QPushButton("Open lesson", objectName="Primary")
        self.lesson.setCursor(Qt.PointingHandCursor)
        self.lesson.clicked.connect(self._open_lesson)
        self.voice = QPushButton("Voice", objectName="Segment")
        self.voice.setCursor(Qt.PointingHandCursor)
        self.voice.clicked.connect(self._open_voice)
        head.addWidget(self.voice, 0, Qt.AlignVCenter)
        head.addWidget(self.lesson, 0, Qt.AlignVCenter)
        head.addWidget(self.ask, 0, Qt.AlignVCenter)
        root.addLayout(head)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.segments = QButtonGroup(self)
        for index, label in enumerate(("Schedule", "Checklist", "Brain")):
            button = QPushButton(label, objectName="Segment", checkable=True)
            button.setCursor(Qt.PointingHandCursor)
            self.segments.addButton(button, index)
            bar.addWidget(button)
        bar.addStretch(1)
        root.addLayout(bar)

        self.body = QBoxLayout(QBoxLayout.LeftToRight)
        self.body.setSpacing(16)
        root.addLayout(self.body, 1)
        self.views = QStackedWidget()
        self.body.addWidget(self.views, 1)

        self.timeline = DayTimeline()
        self.timeline.allow.connect(self._edit_allowed)
        self.timeline.remove.connect(self._delete_appointment)
        self.timeline.opened.connect(lambda: self.scroll.ensureWidgetVisible(self.timeline.detail, 0, 8))
        self.deleted.connect(self._on_deleted)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        self.scroll.setWidget(self.timeline)
        self.timeline.setAutoFillBackground(False)      # setWidget turns it on: dark corners
        self.scroll.viewport().setAutoFillBackground(False)
        schedule = QWidget()
        schedule_layout = QVBoxLayout(schedule)
        schedule_layout.setContentsMargins(0, 0, 0, 0)
        schedule_layout.setSpacing(10)
        strip = QHBoxLayout()
        strip.setSpacing(4)
        self.days = QButtonGroup(self)
        for index in range(7):
            button = QPushButton(objectName="Segment", checkable=True)
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumWidth(0)
            self.days.addButton(button, index)
            strip.addWidget(button, 1)
        self.days.button(0).setChecked(True)
        self.days.idClicked.connect(self._show_day)
        schedule_layout.addLayout(strip)
        schedule_layout.addWidget(self.scroll, 1)
        self.views.addWidget(schedule)
        self.checklist = TodayTab(embedded=True)
        self.views.addWidget(self.checklist)
        brain = QWidget()
        brain_layout = QHBoxLayout(brain)
        brain_layout.setContentsMargins(0, 0, 0, 0)
        self.graph = NoteGraph()
        self.graph.opened.connect(self._show_note)
        brain_layout.addWidget(self.graph, 3)
        self.note = QTextBrowser()
        self.note.setOpenLinks(False)
        self.note.setStyleSheet(f"QTextBrowser{{background:#FFFFFF;border:none;border-radius:14px;padding:12px;"
                                f"font-size:15px;color:{ink};}}")
        self.note.hide()
        brain_layout.addWidget(self.note, 2)
        self.notes_read.connect(self._on_notes)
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
        self.earlier = QPushButton("Show earlier messages", objectName="Segment")
        self.earlier.setCursor(Qt.PointingHandCursor)
        self.earlier.clicked.connect(self._show_earlier)
        self.earlier.hide()
        self.messages.addWidget(self.earlier)
        self.log_area.setWidget(holder)
        bar_range = self.log_area.verticalScrollBar()
        bar_range.rangeChanged.connect(lambda _low, high: bar_range.setValue(high))
        chat_layout.addWidget(self.log_area, 1)
        self.typing = QLabel()
        self.typing.setStyleSheet(f"font-size:14px;color:{muted};background:transparent;")
        self.typing.hide()
        chat_layout.addWidget(self.typing)
        row = QHBoxLayout()
        self.entry = GrowingEntry("Ask Claude")
        self.entry.setObjectName("Entry")
        self.entry.returnPressed.connect(self._send_typed)
        row.addWidget(self.entry)
        self.send = QPushButton("Send", objectName="Primary")
        self.send.clicked.connect(self._send_typed)
        row.addWidget(self.send, 0, Qt.AlignBottom)
        chat_layout.addLayout(row)
        self.body.addWidget(self.chat)
        self._say("Tell me what changed, ask me to add things, start or end a session, or change anything on the board.")
        self._show_history()

        self.segments.idClicked.connect(self._show_view)
        self.segments.button(0).setChecked(True)
        self.replied.connect(self._on_reply)
        planner_chat.listener = self.replied.emit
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
        self.views.setCurrentIndex(index)
        if self._narrow:
            self.ask.setChecked(False)
        self._arrange()
        if index == 2:
            self._load_notes()

    def _toggle_chat(self, on):
        self._chat_open = on
        self._arrange()

    def _arrange(self):
        """The chat opens beside the day when asked for; on a narrow window it takes the day's place."""
        only_chat = self._narrow and self._chat_open
        self.views.setVisible(not only_chat)
        self.chat.setVisible(self._chat_open)
        if self._narrow:
            self.chat.setMinimumWidth(0)
            self.chat.setMaximumWidth(16777215)
        else:
            self._size_chat()

    def _size_chat(self):
        """The panel widens as the conversation grows, up to half the page."""
        wanted = 340 + 30 * max(0, self.messages.count() - 3)
        self.chat.setFixedWidth(max(340, min(wanted, 620, self.width() // 2)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self._narrow and self._chat_open:
            self._size_chat()
        narrow = event.size().width() < NARROW
        if narrow != self._narrow:
            self._narrow = narrow
            self._arrange()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        QTimer.singleShot(0, self._scroll_to_now)

    def _scroll_to_now(self):
        if self._day is None:
            self.scroll.verticalScrollBar().setValue(max(0, int(self.timeline.y_of(datetime.now())) - 90))

    # --- the week ---

    def _show_day(self, index):
        self._day = None if index == 0 else date.today() + timedelta(days=index)
        self.timeline.close_detail()
        self.refresh()
        if self._day:
            self.scroll.verticalScrollBar().setValue(0)
        else:
            QTimer.singleShot(0, self._scroll_to_now)

    def _label_days(self, folder):
        today = date.today()
        if self._day and not today < self._day <= today + timedelta(days=6):      # midnight passed
            self._day = None
        for index in range(7):
            day = today + timedelta(days=index)
            button = self.days.button(index)
            button.setText("Today" if index == 0 else f"{day:%a} {day.day}")
            planned = bool(folder and plan_brain.current_blocks(folder, datetime.combine(day, datetime.min.time())))
            button.setToolTip(f"{day:%A, %B} {day.day}" + ("" if planned else ": nothing planned yet"))
            button.setChecked(day == (self._day or today))

    # --- data ---

    def refresh(self):
        now = datetime.now()
        self._show_coach_messages()
        folder = plan_inbox.plan_folder()
        self._label_days(folder)
        self._label_lesson(folder, now)
        self._label_voice()
        self._take_up_chat(folder)
        self.timeline.today = self._day is None
        if self._day:
            self._refresh_other_day(folder)
            return
        blocks = timeline_blocks(folder, now)
        current = next((x for x in sorted(blocks, key=lambda b: bool(b.get("beside"))) if x["start"] <= now < x["end"]), None)
        later = next((x for x in blocks if x["start"] > now), None)
        if current:
            left = int((current["end"] - now).total_seconds() // 60) + 1
            self.title.setText(current["title"])
            self.sub.setText(f"{left} min left" + (f". Then {later['title']}" if later else ""))
        elif later:
            self.title.setText(f"Next: {later['title']}")
            self.sub.setText(f"Starts at {later['start']:%I:%M %p}".replace(" 0", " "))
        else:
            self.title.setText("Nothing planned")
            self.sub.setText("Claude fills this in every morning. Tell it under Ask Claude if you need it sooner." if folder else
                             "The planner folder is not set up on this computer.")
        self.title.setToolTip(self.title.text())
        self.timeline.set_blocks(blocks)
        if self.views.currentIndex() == 2:
            self._load_notes()

    def _refresh_other_day(self, folder):
        blocks = day_blocks(folder, self._day)
        work = [b for b in blocks if b["planned"] and not plan_inbox.is_rest(b)]
        minutes = sum(int((b["end"] - b["start"]).total_seconds() // 60) for b in work)
        self.title.setText(f"{self._day:%A, %B} {self._day.day}")
        self.sub.setText(f"{len(work)} things, {minutes / 60:.1f} hours of work" if work else "Nothing planned yet")
        self.title.setToolTip(self.title.text())
        self.timeline.set_blocks(blocks)
        if self.views.currentIndex() == 2:
            self._load_notes()

    def _lesson_block(self, folder, now):
        """The lesson that is on now, else the next one today, else None."""
        return next((b for b in (plan_brain.current_blocks(folder, now) if folder else [])
                     if b["end"] > now and teach.is_lesson(b)), None)

    def _open_voice(self):
        from qt_ui import voice_panel
        voice_panel.open_panel(self)

    def _label_voice(self):
        now = voice.status()
        self.voice.setText("Listening" if now["listening"] else "Voice")
        self.voice.setToolTip("The microphone is on. Say \"Claude\", then what you want." if now["listening"]
                              else now["note"] or "Let Claude talk, and listen for its name")

    def _label_lesson(self, folder, now):
        block = self._lesson_block(folder, now)
        self.lesson.setVisible(bool(folder))
        self.lesson.setToolTip("Pick something to be taught" if not block else block["title"] if block["start"] <= now
                               else f"{block['title']}, planned for {block['start']:%I:%M %p}".replace(" 0", " "))

    def _open_lesson(self):
        from qt_ui import lesson_window
        folder = plan_inbox.plan_folder()
        block = self._lesson_block(folder, datetime.now())
        if block or lesson_window._OPEN:
            lesson_window.show_for(folder, block)
            return
        topic, ok = QInputDialog.getText(self, "Open lesson", "What do you want to learn?")
        if ok and topic.strip():
            lesson_window.open_lesson(folder, topic.strip())

    def _load_notes(self):
        """Read on a thread: the folder is a cloud drive, and a slow file must not freeze the window."""
        folder = plan_inbox.plan_folder()
        if not folder or self._reading:
            return
        self._reading = True
        cache = dict(self._note_cache)

        def work():
            found = {}
            for name in plan_brain.notes(folder):
                try:
                    stamp = os.path.getmtime(os.path.join(folder, name))
                except OSError:
                    continue
                old = cache.get(name)
                found[name] = old if old and old[0] == stamp else (stamp, plan_brain.read_note(folder, name))
            self.notes_read.emit(found)

        threading.Thread(target=work, daemon=True).start()

    def _on_notes(self, found):
        self._reading = False
        self._note_cache = found
        self.graph.set_graph(*plan_brain.graph({n: text for n, (_, text) in found.items()}))

    def _show_note(self, name):
        text = self._note_cache.get(name, (0, ""))[1]
        if not text.lstrip().startswith("#"):
            text = f"## {os.path.splitext(name)[0]}\n\n{text}"
        self.note.setMarkdown(re.sub(r"\[\[([^\]]+)\]\]", r"**\1**", text))
        self.note.show()

    def _edit_allowed(self, block_id):
        folder = plan_inbox.plan_folder()
        when = datetime.combine(self._day, datetime.min.time()) if self._day else datetime.now()
        blocks = plan_brain.current_blocks(folder, when)
        block = next((b for b in blocks if str(b["id"]) == block_id), None)
        if not block:
            return
        import plan_task
        import tasks_store
        task = plan_task.for_block(block)
        if plan_task.rules(task):                # it runs on that task's lists, so those are what he changes
            from qt_ui import task_editor
            task_editor.open_task_editor(tasks_store.get_task(task), on_saved=lambda _t: self.refresh())
            return
        for key, label in (("sites", "Websites allowed (comma separated)"),
                           ("apps", "Apps allowed, like code.exe (comma separated)")):
            text, ok = QInputDialog.getText(self, block["title"], label, text=", ".join(block.get(key, [])))
            if not ok:
                return
            block[key] = _split(text)
        plan_brain.save_plan(folder, blocks, when)
        self.refresh()

    def _delete_appointment(self, block_id):
        entry = next((e for e in schedule_inbox.answered("accepted") if f"fam-{e['id']}"[:120] == block_id), None)
        if entry is None:
            return
        told = f" {schedule_inbox.who(entry)} gets an email that it's off." if entry.get("email") else ""
        if QMessageBox.question(self, "Delete appointment",
                                f"Delete \"{schedule_inbox.title(entry)}\"?{told}") != QMessageBox.Yes:
            return
        self.timeline.close_detail()

        def work():
            try:
                schedule_inbox.answer(entry["id"], False)
                self.deleted.emit("")
            except Exception:
                self.deleted.emit("That didn't go through. Check the internet and press Delete again.")

        threading.Thread(target=work, daemon=True).start()

    def _on_deleted(self, problem):
        if problem:
            QMessageBox.warning(self, "Not deleted", problem)
        self.refresh()

    # --- chat ---

    def _say(self, text, mine=False, done=False, at=None):
        label = QLabel(text if mine else re.sub(r"\*\*(.+?)\*\*", r"\1", text))      # shown as plain text
        label.setWordWrap(True)
        label.setTextFormat(Qt.PlainText)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fill, ink = ((self._ink, "#FFFFFF") if mine else ("#E5F4EC", "#14603A") if done else ("#FFFFFF", self._ink))
        label.setStyleSheet(f"background:{fill};color:{ink};border-radius:12px;padding:9px 12px;font-size:14px;")
        self.messages.insertWidget(self.messages.count() if at is None else at, label)
        if not self._narrow and hasattr(self, "chat"):
            self._size_chat()

    def _show_history(self):
        """What was said before Carmen restarted, both here and on the coach card."""
        folder = plan_inbox.plan_folder()
        if folder:
            try:
                planner_chat.bring_back(folder)
            except OSError:
                pass                       # the drive is not there yet: next time
        talk = coach.thread()
        everything = sorted(planner_chat.messages() + talk, key=lambda m: m["at"])
        self._older = everything[:-SHOWN]
        self.earlier.setVisible(bool(self._older))
        for message in everything[-SHOWN:]:
            self._say(message["text"], mine=message["who"] == "me", done=message["who"] == "done")
        if talk:
            self._coach_shown = max(m["at"] for m in talk)

    def _show_earlier(self):
        """The next stretch of older messages, on top, without moving what he is reading."""
        batch, self._older = self._older[-SHOWN:], self._older[:-SHOWN]
        for index, message in enumerate(batch):
            self._say(message["text"], mine=message["who"] == "me", done=message["who"] == "done", at=2 + index)
        self.earlier.setVisible(bool(self._older))

    def _take_up_chat(self, folder):
        """An answer that arrived while this page did not exist, or a question a restart cut off."""
        if not folder:
            return
        if planner_chat.busy():
            if self.send.isEnabled():
                self._busy(True)
            return
        self._on_reply()
        before = len(planner_chat.messages())
        if planner_chat.pick_up(folder, planner_chat.session_state()):
            self._busy(True)
        elif len(planner_chat.messages()) > before:
            self._say(planner_chat.messages()[-1]["text"])

    def _show_coach_messages(self):
        """What the coach card and he said to each other is in this chat too, so there is one place to look."""
        for message in coach.thread():
            if message["at"] > self._coach_shown:
                self._coach_shown = message["at"]
                self._say(message["text"], mine=message["who"] == "me")

    def _animate_typing(self):
        self._dots = self._dots % 3 + 1
        self.typing.setText("Claude is typing" + "." * self._dots)

    def _busy(self, on):
        self.send.setEnabled(not on)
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
        lesson_keeper.write_down(folder, "Chat", "Today chat", "Lucas", shown or message)
        self.ask.setChecked(True)
        self._busy(True)
        planner_chat.send(folder, message, planner_chat.session_state())

    def _confirm(self, question):
        return assistant.ask_him(question)

    def _open_page(self, key):
        window = self.window()
        if key in getattr(window, "_pages", {}):
            window._show_tab(key)

    def _on_reply(self, *_):
        taken = planner_chat.take_reply()
        if taken is None:
            return
        ok, reply, asked = taken
        for did in planner_chat.take_done():
            self._say(did, done=True)
        text, actions = plan_actions.split(reply) if ok else (reply, [])
        if text:
            self._add("claude", text)
            folder = plan_inbox.plan_folder()
            if folder and ok:
                lesson_keeper.write_down(folder, "Chat", "Today chat", "Claude", text)
        if not ok and asked and not self.entry.text().strip():
            self.entry.setText(asked)                 # it didn't get through: ready to send again
        results = plan_actions.execute(actions, confirm=self._confirm, open_page=self._open_page)
        if results:
            self._add("done", "\n".join(results))
            self.checklist.refresh(force=True)
        self._busy(False)
        self.refresh()

    def _add(self, who, text):
        planner_chat.add(who, text)
        self._say(text, done=who == "done")
