"""A lesson inside Carmen: its own Claude session working in the brain folder. It sends itself, the notes are
written straight into the brain, and at the end of the block it is told to wrap up."""
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timedelta

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QGuiApplication, QImage, QKeySequence
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

import lesson_keeper
import paths
import teach
import theme
from qt_ui import tool_window

_OPEN = []
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lesson_assets", "page.html")
CHECK_IN_MINUTES = 10            # no answer for this long: ask if he is there
AWAY_MINUTES = 20                # and for this long: save the note as it stands
KINDS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".pdf")


def pictures_folder():
    """Where attached pictures are copied for the lesson's Claude to read."""
    folder = paths.private_path("lesson_pictures")
    os.makedirs(folder, exist_ok=True)
    return folder
AWAY = ("I have not answered for a while, so I may be gone. Do not ask me anything new. Update the lesson note now: covered, "
        "what I got wrong, the exact question we stopped at, what is left. No 'Another session' line yet, I may come back.")
BACK = ("Carmen restarted in the middle of our lesson. Say in one line where we were, then ask me the question we stopped at "
        "again.")


def ask(folder, message, session, first, run=subprocess.run):
    """(ok, reply) from this lesson's own Claude session."""
    exe = shutil.which("claude")
    if not exe:
        return False, "Claude Code is not installed or not on PATH on this computer."
    command = [exe, "-p", "--tools", "Read,Glob,Grep,Write", "--permission-mode", "acceptEdits",
               "--strict-mcp-config", "--add-dir", pictures_folder(), "--session-id" if first else "--resume", session]
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
    try:
        done = run(command, env=env, input=message, cwd=folder, capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=600,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"Claude did not answer: {type(e).__name__}."
    if done.returncode != 0:
        return False, (done.stderr or done.stdout or "Claude failed.").strip()[:500]
    return True, done.stdout.strip()


class LessonWindow(QWidget):
    replied = Signal(bool, str)

    def __init__(self, folder, topic, until=None, ask_fn=ask, resume=None):
        """`resume` is (session, what was said last) for a lesson that was cut off."""
        super().__init__(None, Qt.Window)
        self.topic = topic
        self._folder, self._ask = folder, ask_fn
        self._session = resume[0] if resume else str(uuid.uuid4())
        self._first, self._busy, self._wrap = resume is None, False, False
        self._quiet_since, self._asked_if_there, self._saved_away = None, False, False
        self._wrapping = self._over = False
        colours = theme.current_colours()
        self._ink = colours["ink"]
        self.setWindowTitle("Lesson")
        self.setObjectName("PopupBg")
        self.resize(760, 860)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        title = QLabel(" ".join(topic.split())[:80])
        title.setWordWrap(True)
        title.setStyleSheet(f"color:{self._ink};font-size:18px;font-weight:700;background:transparent;")
        layout.addWidget(title)

        self.web, self._loaded, self._queue = self._web_view(), False, []
        if self.web:
            self.web.loadFinished.connect(self._page_ready)
            self.web.setUrl(QUrl.fromLocalFile(PAGE))
            layout.addWidget(self.web, 1)
        else:
            self._plain_log(layout)
        self.typing = QLabel("Claude is thinking...")
        self.typing.setStyleSheet(f"color:{colours['muted']};font-size:14px;background:transparent;")
        layout.addWidget(self.typing)

        self._pictures = []
        self.attached = QPushButton()                  # what goes with the next message; a click takes it off again
        self.attached.setStyleSheet(f"background:transparent;color:{colours['muted']};border:none;font-size:14px;text-align:left;")
        self.attached.clicked.connect(self._drop_pictures)
        self.attached.hide()
        layout.addWidget(self.attached)
        self.setAcceptDrops(True)

        row = QHBoxLayout()
        self.attach_button = QPushButton("Add picture")
        self.attach_button.setStyleSheet(f"background:#FFFFFF;color:{self._ink};border:1px solid #DDDFE8;border-radius:10px;"
                                         "padding:9px 14px;font-size:14px;")
        self.attach_button.clicked.connect(self._pick_pictures)
        row.addWidget(self.attach_button)
        self.entry = QLineEdit(placeholderText="Answer here, or say stop")
        self.entry.setStyleSheet(f"background:#FFFFFF;color:{self._ink};border:1px solid #DDDFE8;"
                                 "border-radius:10px;padding:9px;font-size:14px;")
        self.entry.returnPressed.connect(self._typed)
        self.entry.installEventFilter(self)            # Ctrl+V with a picture on the clipboard attaches it
        self.entry.setAcceptDrops(False)               # a dropped file is attached, not typed in as its address
        row.addWidget(self.entry)
        self.button = QPushButton("Send")
        self.button.setStyleSheet(f"background:{self._ink};color:#FFFFFF;border:none;border-radius:10px;"
                                  "padding:9px 18px;font-size:14px;font-weight:700;")
        self.button.clicked.connect(self._typed)
        row.addWidget(self.button)
        layout.addLayout(row)

        self.replied.connect(self._on_reply)
        if until and until > datetime.now():
            QTimer.singleShot(int((until - datetime.now()).total_seconds() * 1000), self.wrap_up)
        self._presence = QTimer(self)
        self._presence.timeout.connect(self.check_in)
        self._presence.start(30_000)
        if resume:
            for who, text in resume[1]:
                self._say(text, mine=who == "me")
            self.send(BACK, shown=None)
        else:
            lesson_keeper.begin(self._session, folder, topic, until)
            self.send(teach.prompt(topic, until), shown=None)

    def _web_view(self):
        """Draws the lesson with real maths. None when there is no web engine (and in tests, where it crashes)."""
        if "pytest" in sys.modules or os.environ.get("CARMEN_NO_WEBENGINE"):
            return None
        try:
            from PySide6.QtWebEngineWidgets import QWebEngineView
            return QWebEngineView()
        except Exception:
            return None

    def _plain_log(self, layout):
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea{background:transparent;border:none;}")
        holder = QWidget()
        holder.setStyleSheet("background:transparent;")
        self.messages = QVBoxLayout(holder)
        self.messages.addStretch(1)
        self.scroll.setWidget(holder)
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _low, high: bar.setValue(high))
        layout.addWidget(self.scroll, 1)

    def _page_ready(self, ok):
        self._loaded = ok
        queued, self._queue = self._queue, []
        for text, mine in queued:
            self._say(text, mine)

    def _say(self, text, mine=False):
        if self.web:
            if not self._loaded:
                self._queue.append((text, mine))
            else:
                self.web.page().runJavaScript(f"add({json.dumps(text)},{json.dumps(mine)})")
            return
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.MarkdownText if not mine else Qt.PlainText)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        fill, ink = (self._ink, "#FFFFFF") if mine else ("#FFFFFF", self._ink)
        label.setStyleSheet(f"background:{fill};color:{ink};border-radius:12px;padding:10px 12px;font-size:15px;")
        self.messages.addWidget(label)

    def attach(self, source):
        """A file's path, or a picture off the clipboard: copied, and sent with the next message."""
        name = uuid.uuid4().hex[:12]
        if isinstance(source, QImage):
            target = os.path.join(pictures_folder(), name + ".png")
            if source.isNull() or not source.save(target):
                return
        else:
            kind = os.path.splitext(source)[1].lower()
            if kind not in KINDS or not os.path.isfile(source):
                return
            target = os.path.join(pictures_folder(), name + kind)
            shutil.copyfile(source, target)
        self._pictures.append(target)
        count = len(self._pictures)
        self.attached.setText(f"{count} picture{'s' if count > 1 else ''} attached. Click to remove.")
        self.attached.show()

    def _pick_pictures(self):
        found, _ = QFileDialog.getOpenFileNames(self, "Add pictures", "", f"Pictures ({' '.join('*' + k for k in KINDS)})")
        for path in found:
            self.attach(path)

    def _drop_pictures(self):
        self._pictures = []
        self.attached.hide()

    def eventFilter(self, watched, event):
        if watched is self.entry and event.type() == QEvent.KeyPress and event.matches(QKeySequence.Paste):
            clip = QGuiApplication.clipboard().mimeData()
            if clip.hasImage():
                self.attach(QImage(clip.imageData()))
                return True
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event):
        data = event.mimeData()
        if data.hasUrls():
            for url in data.urls():
                self.attach(url.toLocalFile())
        elif data.hasImage():
            self.attach(QImage(data.imageData()))
        event.acceptProposedAction()

    def _typed(self):
        text = self.entry.text().strip()
        if (text or self._pictures) and not self._busy:
            self.entry.clear()
            self._asked_if_there = self._saved_away = False
            pictures, self._pictures = self._pictures, []
            self.attached.hide()
            shown, message = text, text
            if pictures:
                note = f"{len(pictures)} picture{'s' if len(pictures) > 1 else ''}"
                shown = f"{text}\n[{note}]".strip()
                message = f"{text}\n(He attached {note}. Read them before you answer: {', '.join(pictures)})".strip()
            lesson_keeper.heard(self._session, "me", shown)
            self.send(message, shown=shown)

    def check_in(self, now=None):
        """He has gone quiet. Asks once, then has the note saved, so walking off never costs him the lesson."""
        if self._busy or self._over or self._quiet_since is None:
            return
        quiet = (now or datetime.now()) - self._quiet_since
        if quiet >= timedelta(minutes=AWAY_MINUTES) and not self._saved_away:
            self._saved_away = True
            self.send(AWAY, shown=None)
        elif quiet >= timedelta(minutes=CHECK_IN_MINUTES) and not self._asked_if_there:
            self._asked_if_there = True
            self._say("Still there? If you're working on paper, take your time. If you leave, this gets saved.")
            tool_window.bring_up(self, activate=False)

    def wrap_up(self):
        if self._over or lesson_keeper.finished(self._session):
            self._over = True                 # he said stop, and the note is done
        elif self._busy:
            self._wrap = True
        else:
            self._wrapping = True
            self.send(lesson_keeper.WRAP_UP, shown="Time is up")

    def closeEvent(self, event):
        """Closing is leaving: the note gets finished without the window."""
        self._presence.stop()
        if self in _OPEN:
            _OPEN.remove(self)
        # Closed by him: finish it. Closed because Carmen is restarting: it comes back.
        lesson_keeper.let_go(self._session, closed=event.spontaneous())
        super().closeEvent(event)

    def send(self, message, shown):
        if shown:
            self._say(shown, mine=True)
        self._busy = True
        self.button.setEnabled(False)
        self.typing.show()
        first = self._first

        def work():
            try:
                ok, reply = self._ask(self._folder, f"(Now {datetime.now():%Y-%m-%d %H:%M})\n{message}",
                                      self._session, first)
            except Exception as e:
                ok, reply = False, f"Something went wrong: {e}"
            self.replied.emit(ok, reply)

        threading.Thread(target=work, daemon=True).start()

    def _on_reply(self, ok, reply):
        self._first = self._first and not ok
        self._busy = False
        self.button.setEnabled(True)
        self.typing.hide()
        self._say(reply)
        if ok:
            lesson_keeper.heard(self._session, "claude", reply)
        if not self._saved_away:
            self._quiet_since = datetime.now()
        self.entry.setFocus()
        if self._wrapping:
            self._wrapping, self._over = False, True
            if not lesson_keeper.finished(self._session):
                lesson_keeper.let_go(self._session, closed=True)      # Claude could not save it: tried again later
        if self._wrap:
            self._wrap = False
            self.wrap_up()


def reopen(session, entry):
    """A lesson that was cut off by a restart, where it stopped."""
    until = datetime.fromisoformat(entry["until"]) if entry["until"] else None
    _show(LessonWindow(entry["folder"], entry["topic"], until, resume=(session, entry["talk"])))


def show_for(folder, block):
    """The lesson for the block that is on: the open window, the one he closed where it stopped, or a new one."""
    if _OPEN:
        tool_window.bring_up(_OPEN[-1])
        return _OPEN[-1]
    topic = f"{block['title']}. {block.get('todo', '')}"
    found = lesson_keeper.take_back(topic)
    if found:
        reopen(*found)
        return _OPEN[-1]
    return open_lesson(folder, topic, block["end"])


def open_lesson(folder, topic, until=None):
    same = next((w for w in _OPEN if w.topic == topic), None)      # he opened it before its block started
    if same:
        tool_window.bring_up(same)
        return same
    return _show(LessonWindow(folder, topic, until))


def _show(window):
    _OPEN.append(window)
    tool_window.bring_up(window)
    return window
