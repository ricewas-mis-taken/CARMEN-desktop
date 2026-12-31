"""A lesson inside Carmen: its own Claude session working in the brain folder. It sends itself, the notes are
written straight into the brain, and at the end of the block it is told to wrap up."""
import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

import teach
import theme
from qt_ui import tool_window

_OPEN = []
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lesson_assets", "page.html")
WRAP_UP = "Time is up. Do not ask me anything else: save the lesson note now with its 'Another session' line."


def ask(folder, message, session, first, run=subprocess.run):
    """(ok, reply) from this lesson's own Claude session."""
    exe = shutil.which("claude")
    if not exe:
        return False, "Claude Code is not installed or not on PATH on this computer."
    command = [exe, "-p", "--tools", "Read,Glob,Grep,Write", "--permission-mode", "acceptEdits",
               "--strict-mcp-config", "--session-id" if first else "--resume", session]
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

    def __init__(self, folder, topic, until=None, ask_fn=ask):
        super().__init__(None, Qt.Window)
        self._folder, self._ask = folder, ask_fn
        self._session, self._first, self._busy, self._wrap = str(uuid.uuid4()), True, False, False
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

        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="Answer here, or say stop")
        self.entry.setStyleSheet(f"background:#FFFFFF;color:{self._ink};border:1px solid #DDDFE8;"
                                 "border-radius:10px;padding:9px;font-size:14px;")
        self.entry.returnPressed.connect(self._typed)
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

    def _typed(self):
        text = self.entry.text().strip()
        if text and not self._busy:
            self.entry.clear()
            self.send(text, shown=text)

    def wrap_up(self):
        if self._busy:
            self._wrap = True
        else:
            self.send(WRAP_UP, shown="Time is up")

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
        self.entry.setFocus()
        if self._wrap:
            self._wrap = False
            self.wrap_up()


def open_lesson(folder, topic, until=None):
    window = LessonWindow(folder, topic, until)
    _OPEN.append(window)
    tool_window.bring_up(window)
    return window
