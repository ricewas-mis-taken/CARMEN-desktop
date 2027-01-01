"""The card for the end of a planned block: done, not done, and what to do with the time."""
import threading
from datetime import datetime, timedelta

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

import block_end
import coach
import plan_inbox
import session_manager
import theme
from qt_ui import tool_window

WIDTH = 400
_window = None


def _clock(moment):
    return f"{moment:%I:%M}".lstrip("0")


class FinishCard(QWidget):
    def __init__(self, title):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        tool_window.keep_visible(self)
        self.setWindowTitle("Carmen Focus: block over")
        self.setFixedWidth(WIDTH)
        self.block_title = title
        colours = theme.current_colours()
        self._background = colours["sidebar"]
        self._accent = theme.darken(colours["accent"], 0.2)
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(22, 18, 22, 18)
        self._body = None
        self.buttons, self.entry = {}, None

    # --- drawing a step ---

    def _step(self, heading, text="", buttons=(), ask=None, then=None):
        if self._body is not None:
            self._outer.removeWidget(self._body)
            self._body.hide()
            self._body.deleteLater()
        self._body = QWidget()
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        for words, style in ((heading, "color:#F7F8FA;font-size:19px;font-weight:600;"),
                             (text, "color:#CFCCE2;font-size:15px;")):
            if words:
                label = QLabel(words)
                label.setTextFormat(Qt.PlainText)
                label.setWordWrap(True)
                label.setStyleSheet(style)
                label.setFixedWidth(WIDTH - 44)
                label.ensurePolished()
                label.setMinimumHeight(label.heightForWidth(WIDTH - 44))      # or the card opens too short for it
                layout.addWidget(label)
        self.entry = None
        if ask:
            self.entry = QLineEdit(placeholderText=ask)
            self.entry.setMaxLength(300)
            self.entry.setStyleSheet("QLineEdit{background:rgba(255,255,255,0.12);color:#F7F8FA;border:none;"
                                     "border-radius:10px;padding:9px 12px;font-size:15px;}")
            self.entry.returnPressed.connect(lambda: self.entry.text().strip() and then(self.entry.text().strip()))
            layout.addWidget(self.entry)
        self.buttons = {}
        for row_of in buttons:
            row = QHBoxLayout()
            row.setSpacing(8)
            for name, main, action in row_of:
                button = QPushButton(name)
                button.setCursor(Qt.PointingHandCursor)
                button.setMinimumHeight(38)
                fill = self._accent if main else "rgba(255,255,255,0.14)"
                button.setStyleSheet(f"QPushButton{{background:{fill};color:#FFFFFF;border:none;border-radius:10px;"
                                     "padding:0 12px;font-size:14px;font-weight:600;}"
                                     "QPushButton:hover{border:1px solid rgba(255,255,255,0.5);}")
                button.clicked.connect(lambda _=False, a=action: a())
                self.buttons[name] = button
                row.addWidget(button)
            layout.addLayout(row)
        self._outer.addWidget(self._body)
        if self.isVisible():
            self._body.show()      # a hidden child counts for nothing: the card would shrink to a strip
        bottom = self.y() + self.height()
        self.adjustSize()
        if self.isVisible():
            self.move(self.x(), max(0, bottom - self.height()))
        if self.entry is not None:
            self.activateWindow()
            self.entry.setFocus()

    # --- while the block is still on ---

    def ask_end(self):
        self._step(f"Done with {self.block_title}?", "", [
            [("I'm done", True, self._what), ("Stop, not done", False, self._left)],
            [("Keep working", False, self.close)]])

    def _what(self):
        self._step("What did you get done?", "One line. Claude checks it against what the block was for.",
                   [[("Back", False, self.ask_end)]], "Then press Enter", self._finished)

    def _left(self):
        self._step("What's left?", "One line on what's left and why you're stopping. The rest gets a new time.",
                   [[("Back", False, self.ask_end)]], "Then press Enter", self._stopped)

    def _end(self, reason):
        status = session_manager.get_status()
        if status.get("isActive") and session_manager.is_block(status) and status.get("eventTitle") == self.block_title:
            session_manager.end_session(end_type="manual", reason=reason)
            import sys
            lessons = sys.modules.get("qt_ui.lesson_window")
            for window in list(lessons._OPEN) if lessons else ():
                window.wrap_up()                 # its block is over: save the note

    def _finished(self, what):
        self._end(f"done early: {what}")
        self._review_or(self.offer_time)

    def _stopped(self, left):
        self._end(f"not finished: {left}")       # the coach reads the reason and finds time for the rest
        self._step("Got it.", "Claude is finding a time for the rest.", [[("Close", True, self.close)]])

    # --- the time ran out ---

    def ask_over(self):
        self._step(f"Time's up on {self.block_title}.", "Did you finish?", [
            [("Finished", True, lambda: self._review_or(self._thanks))],
            [("10 more min", False, lambda: self._more(10)), ("25 more min", False, lambda: self._more(25))],
            [("Do the rest later", False, self._later)]])

    def _thanks(self):
        coach.record(f"He finished {self.block_title}.")
        self.close()

    def _more(self, minutes):
        now, blocks = datetime.now(), block_end.today()
        block = block_end.ended_block(self.block_title, blocks, now)
        made = block and block_end.keep_going(block, blocks, minutes, now)
        if not made:
            self._step("That doesn't fit today.", "", [[("Do the rest later", True, self._later),
                                                        ("Close", False, self.close)]])
            return
        status = session_manager.get_status()
        if status.get("isActive") and session_manager.is_block(status) and status.get("eventTitle") != self.block_title:
            session_manager.end_session("manual", plan_inbox.MOVED)      # the next one had begun: it moves back instead
        block_end.save(made[0], now, begin=made[1])
        self.close()

    def _later(self):
        title = self.block_title
        threading.Thread(target=lambda: coach.reply(f"Time ran out on {title} and it isn't finished. Find a time for the rest."),
                         daemon=True).start()
        self.close()

    # --- after ---

    def _review_or(self, then):
        """A finished USACO review also comes off the review list, once he says how it went."""
        problem, entry = block_end.review_problem(self.block_title), block_end.last_session()
        if not problem or not entry or entry.get("eventTitle") != self.block_title:
            then()
            return

        def log(alone):
            block_end.log_review(problem, entry, alone)
            then()
        self._step(f"How did {problem['name']} go?", "This logs the review, so it isn't planned again too soon.", [
            [("Solved it alone", True, lambda: log(True)), ("Needed help", False, lambda: log(False))],
            [("Don't log it", False, then)]])

    def offer_time(self):
        now, blocks = datetime.now(), block_end.today()
        following = block_end.next_block(blocks, now, skip_breaks=True)
        can_start = block_end.start_next(blocks, now)
        if following is None:
            self._step("Done, and nothing left today.", "Go have a life.", [[("Close", True, self.close)]])
            return
        minutes = int((following["start"] - now).total_seconds() // 60)
        rows = [[("Take the break", True, self._break)]]
        text = f"You have {minutes} min until {following['title']} at {_clock(following['start'])}."
        if can_start:
            rows.append([(f"Start {can_start[1]['title']} now"[:44], False, self._next)])
            text += " Or start the next thing now and get that time before your next meal."
        self._step("Nice, that time is yours.", text, rows)

    def _break(self):
        now = datetime.now()
        block_end.save(block_end.break_until_next(block_end.today(), now), now)
        self.close()

    def _next(self):
        now = datetime.now()
        made = block_end.start_next(block_end.today(), now)
        if made:
            block_end.save(made[0], now, begin=made[1])
        self.close()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._background))
        painter.drawRoundedRect(QRectF(self.rect()), 18, 18)


def _open(title, step, activate):
    global _window
    if _window is not None:
        _window.close()
    _window = FinishCard(title)
    getattr(_window, step)()
    area = QGuiApplication.primaryScreen().availableGeometry()       # left of the corner the other cards use
    _window.move(max(0, area.right() - 2 * WIDTH - 48), area.bottom() - _window.height() - 24)
    tool_window.bring_up(_window, activate=activate)
    return _window


def end_running():
    """Handles End for a planned block. False when what is running isn't one, so the usual End applies."""
    status = session_manager.get_status()
    if not (status.get("isActive") and session_manager.is_block(status) and plan_inbox.plan_folder()):
        return False
    _open(status.get("eventTitle") or "this block", "ask_end", True)
    return True


def after_review(title):
    """He finished a planned review on the Review page: the time that is left is his, like any block done early."""
    if plan_inbox.plan_folder():
        _open(title, "offer_time", True)


def after_natural_end():
    """A session ran out. Asks about it if it was a planned block that nothing else is asking about."""
    import teach
    entry, now = block_end.last_session(), datetime.now()
    if not plan_inbox.plan_folder() or not entry or entry.get("endType") != "natural" \
            or abs((now - datetime.fromisoformat(entry["endTime"])).total_seconds()) > 120:
        return
    title, blocks = entry.get("eventTitle") or "", block_end.today(now)
    block = block_end.ended_block(title, blocks, now)
    following = block_end.next_block(blocks, now - timedelta(minutes=1), work_only=True)
    if block and teach.is_lesson(block):
        return                                   # the lesson wraps itself up
    if following and following["start"] <= now + timedelta(minutes=2) and following["title"][:12] == title[:12]:
        return                                   # one long thing in two blocks, like a mock
    _open(title, "ask_over", False)
