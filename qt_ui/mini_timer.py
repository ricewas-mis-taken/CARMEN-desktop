"""Small always-on-top timer window, opened from the tray menu.

Counts down inside a ring for timed sessions; for count-up sessions (until
burnout, reviews) it shows a plain stopwatch with no ring. The name and what
state it is in sit at the top, Pause (and Finish) in the middle, and under them
a quiet End with arrows to switch between the timers there are (the running
session, sessions waiting behind it, reviews). It wears the chosen colour
theme. Frameless: drag anywhere to move, drag any edge or corner to resize,
the small x (top right) closes it. Position and size are remembered.
"""
import sys
import traceback

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QWidget

import config
import plan_inbox
from calendar_log import logger
import review_store
import screen_guard
import session_manager
import tasks_store
import theme
from qt_ui import pause_reason

REFRESH_MS = 500
RING_TRACK = QColor(255, 255, 255, 38)
TEXT = QColor("#F7F8FA")
RESIZE_MARGIN = 6
MAX_SIZE = (480, 540)     # a runaway drag can never make it huge
DEFAULT_SIZE = (260, 300)
END_SIZE = QSize(64, 24)
MIN_SIZE = (230, 220)
HEADER = 38
FOOTER = 32          # End, with the arrows at its sides
SAVE_DELAY_MS = 400
TASK_HEIGHT = 84    # room under the ring for a planned block's to-do
CLICK_SLOP = 5     # pixels of movement that still count as a click, not a drag


def format_clock(seconds):
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def visible_geometry(saved, screens):
    """The saved [x, y, w, h] if it still lands on one of `screens` (a list of
    QRect), else None -- e.g. a monitor that has since been unplugged."""
    if not (isinstance(saved, (list, tuple)) and len(saved) == 4
            and all(isinstance(v, int) and not isinstance(v, bool) for v in saved)):
        return None
    x, y, w, h = saved
    if w < 50 or h < 50:
        return None
    rect = QRect(x, y, w, h)
    return list(saved) if any(screen.intersects(rect) for screen in screens) else None


def size_ratio(size, screen):
    """The window's size as a share of its screen's usable area: [width share, height share]."""
    return [size[0] / max(1, screen.width()), size[1] / max(1, screen.height())]


def scaled_size(ratio, screen, minimum=MIN_SIZE, maximum=MAX_SIZE):
    """That share of another screen, kept within the window's own limits."""
    width = round(ratio[0] * screen.width())
    height = round(ratio[1] * screen.height())
    return max(minimum[0], min(maximum[0], width)), max(minimum[1], min(maximum[1], height))


def describe(status):
    """What the window should show for a /status-shaped dict:
    (label, clock_text, ring_fraction_or_None, can_pause)."""
    if not status["isActive"]:
        return "No session", "--:--", None, False
    if session_manager.is_first_attempt(status):
        label = "First attempt"
    elif status.get("reviewProblemName"):
        label = f"Review: {status['reviewProblemName']}"
    else:
        label = status.get("eventTitle") or "Focus session"
    pomo = status.get("pomodoro")
    if pomo is not None:
        phase = "Break" if status.get("isBreak") else "Focus"
        label = f"{phase} {pomo['currentCycle']}/{pomo['totalCycles']} - {label}"

    counts_up = status.get("isBurnout") or status.get("reviewProblemName")
    if counts_up:
        elapsed = tasks_store.worked_seconds(
            status.get("startTime"), None, status.get("violationLog")
        ) if status.get("startTime") else 0
        return label, format_clock(elapsed + status.get("carriedSeconds", 0)), None, True

    remaining = status["secondsRemaining"]
    if pomo is not None:
        total = (pomo["breakMinutes"] if status.get("isBreak") else pomo["focusMinutes"]) * 60
    else:
        worked = tasks_store.worked_seconds(
            status.get("startTime"), None, status.get("violationLog")
        ) if status.get("startTime") else 0
        total = worked + remaining
    done = 1 - remaining / total if total > 0 else 0
    return label, format_clock(remaining), min(1.0, max(0.0, done)), True


def timers():
    """Every timer the mini window can show, running one first: [{"key", "kind", "view"}]. kind is "session"
    (the running one), "parked" (a session waiting behind it) or "review" (a review timed on its own; "active"
    in its view when it is the one running or paused beside the session)."""
    status = session_manager.get_status()
    items = []
    if status["isActive"]:
        items.append({"key": ("session",), "kind": "session", "view": status})
    for parked in status.get("parkedSessions") or []:
        items.append({"key": ("parked", parked["parkId"]), "kind": "parked",
                      "view": {**parked, "isActive": True, "isPaused": True}})
    try:
        active = review_store.get_active_review()
        if active:
            items.append({"key": ("review", active["token"]), "kind": "review", "view": {**active, "active": True}})
        for parked in review_store.list_parked_reviews():
            items.append({"key": ("review", parked["token"]), "kind": "review",
                          "view": {**parked, "active": False, "isPaused": True}})
    except Exception:
        logger.exception("mini timer: could not list the reviews")
    return items


def describe_timer(item):
    """(label, clock, ring fraction or None, action text, can act, can end, paused) for one timer."""
    kind, view = item["kind"], item["view"]
    if kind == "review":
        label = f"Review: {view['problemName']}"
        paused = bool(view.get("isPaused"))
        action = "Resume" if paused else "Pause"
        return label, format_clock(view["elapsedSeconds"]), None, action, True, bool(view.get("active")), paused
    label, clock, fraction, can_pause = describe(view)
    if kind == "parked":
        return label, clock, fraction, "Switch to this", True, True, True
    paused = bool(view.get("isPaused"))
    return label, clock, fraction, "Resume" if paused else "Pause", can_pause, can_pause, paused


def can_finish(item):
    """True when this timer is a review that is running now: it gets a Finish button that records it."""
    kind, view = item["kind"], item["view"]
    if kind == "review":
        return bool(view.get("active"))
    if kind == "session":
        return bool(view.get("reviewProblemName") or session_manager.is_first_attempt(view))
    return False


class _EndButton(QPushButton):
    """End takes a double click, so one stray tap can't end a timer; one click only says so."""
    doubled = Signal()

    def mouseDoubleClickEvent(self, event):
        self.doubled.emit()


class MiniTimer(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        from qt_ui import tool_window
        tool_window.keep_visible(self)      # the mini timer floats over other apps on a Mac too
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setMinimumSize(*MIN_SIZE)
        self.setMaximumSize(*MAX_SIZE)
        self._screen = None
        self._resize_edges = Qt.Edge(0)
        self._resize_start = None
        self.setWindowTitle("Carmen Focus timer")
        self._drag_offset = None
        self._closed_by_user = False
        self._press_point = QPointF()
        self._press_on_clock = False
        self._dragged = False
        self._label = ""
        self._clock = "--:--"
        self._fraction = None
        self._task = ""
        self._task_room = 0        # how much taller the window is for the to-do

        self._key = ("session",)      # which timer is showing (see timers())
        self._items = []
        self._index = 0
        self._colours = None
        self._can_end = False
        self._paused = False

        self._button = QPushButton("Pause", self)
        self._button.setCursor(Qt.PointingHandCursor)
        self._button.clicked.connect(self._toggle_pause)

        self._finish = QPushButton("Finish", self)
        self._finish.setCursor(Qt.PointingHandCursor)
        self._finish.clicked.connect(self._finish_review)
        self._finish.hide()
        self._show_finish = False
        self._frozen = {}              # timer key -> the clock it stopped on, while its "How did it go?" is open

        self._end = _EndButton("End", self)
        self._end.setCursor(Qt.PointingHandCursor)
        self._end.setFixedSize(END_SIZE)
        self._end.clicked.connect(self._hint_end)
        self._end.doubled.connect(self._end_timer)
        self._hint = False
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.setInterval(2200)
        self._hint_timer.timeout.connect(self._clear_hint)

        self._prev = QPushButton("\u2039", self)
        self._next = QPushButton("\u203a", self)
        for arrow, step in ((self._prev, -1), (self._next, 1)):
            arrow.setFixedSize(24, 30)
            arrow.setCursor(Qt.PointingHandCursor)
            arrow.setToolTip("Previous timer" if step < 0 else "Next timer")
            arrow.clicked.connect(lambda _=False, d=step: self._step(d))

        self._close = QPushButton("\u2715", self)
        self._close.setFixedSize(18, 18)
        self._close.setCursor(Qt.PointingHandCursor)
        self._close.clicked.connect(self._close_by_user)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._save_geometry)

        self._restore_geometry()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.timeout.connect(self._keep_in_view)
        self._timer.start(REFRESH_MS)
        # The screens are only looked at after Qt says they changed (a monitor added, removed or slept), and a
        # moment later: walking the screen list every second while Windows is tearing one down crashed Qt.
        self._check_screens = False
        app = QGuiApplication.instance()
        for signal in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            signal.connect(self._screens_changed)
        self.refresh()

    # --- remembered position and size ---

    def _restore_geometry(self):
        screens = [screen.availableGeometry() for screen in QGuiApplication.screens()]
        saved = visible_geometry(config.load_config().get("miniTimerGeometry"), screens)
        if saved:
            self.setGeometry(*saved)
        else:
            self.resize(*DEFAULT_SIZE)

    def _save_geometry(self):
        geometry = self.geometry()
        value = [geometry.x(), geometry.y(), geometry.width(), geometry.height() - self._task_room]
        config.update_config(lambda cfg: cfg.update({"miniTimerGeometry": value}))

    def moveEvent(self, event):
        super().moveEvent(event)
        self._check_screens = True          # it has moved: is it still on a screen?
        self._save_timer.start()

    def _follow_screen(self):
        """Moved onto a monitor of another size: the window keeps the same share of it, so it looks the same size."""
        screen = self.screen()
        if screen is None or screen is self._screen:
            return
        first = self._screen is None
        self._screen = screen
        ratio = config.load_config().get("miniTimerRatio")
        if first or not (isinstance(ratio, (list, tuple)) and len(ratio) == 2):
            return
        width, height = scaled_size(ratio, screen.availableGeometry())
        self.resize(width, height)

    def _remember_ratio(self):
        """After the user resizes it by hand: remember how big that is on this monitor."""
        screen = self.screen()
        if screen is None:
            return
        value = size_ratio((self.width(), self.height() - self._task_room), screen.availableGeometry())
        config.update_config(lambda cfg: cfg.update({"miniTimerRatio": value}))

    def _close_by_user(self):
        self._closed_by_user = True
        self.close()

    def _screens_changed(self, *_args):
        QTimer.singleShot(1500, self._flag_screen_check)

    def _flag_screen_check(self):
        self._check_screens = True

    def _on_a_screen(self):
        screens = [screen.availableGeometry() for screen in QGuiApplication.screens()]
        return any(screen.intersects(self.frameGeometry()) for screen in screens)

    def hideEvent(self, event):
        if not self._closed_by_user and not event.spontaneous():
            logger.warning("mini timer hidden without the x: %s", "".join(traceback.format_stack(limit=8)))
        super().hideEvent(event)

    def _keep_in_view(self):
        """A notification (or another topmost window) can push this window out of view:
        Windows drops it from the top or hides/minimises it. Unless the x was clicked,
        bring it back and re-assert always-on-top, without taking focus."""
        if self._closed_by_user or screen_guard.settling():     # monitors are changing: leave the window alone
            return
        if self.isMinimized():
            self.showNormal()
        elif not self.isVisible():
            self.show()
        if self._check_screens:
            self._check_screens = False
            off_screen = not self._on_a_screen()
        else:
            off_screen = False
        if off_screen:
            # A monitor was unplugged, slept or reconfigured and left it off every screen.
            home = QGuiApplication.primaryScreen().availableGeometry()
            self.move(home.right() - self.width() - 24, home.top() + 24)
        if sys.platform == "win32":
            try:
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = int(self.winId())
                hidden = not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd)
                if hidden:
                    # Windows hid it behind Qt's back (a toast or another app); Qt still thinks it is shown.
                    logger.warning("mini timer was hidden by the system (visible=%s, minimised=%s); showing it again",
                                   bool(user32.IsWindowVisible(hwnd)), bool(user32.IsIconic(hwnd)))
                    user32.ShowWindow(hwnd, 4)                                # SW_SHOWNOACTIVATE
                # Only when it has actually lost the top spot: calling this twice a second on a window Qt owns
                # makes Qt redo its screen and geometry bookkeeping every time.
                on_top = bool(user32.GetWindowLongW(hwnd, -20) & 0x8)         # GWL_EXSTYLE, WS_EX_TOPMOST
                if hidden or not on_top:
                    HWND_TOPMOST, FLAGS = -1, 0x0001 | 0x0002 | 0x0010 | 0x0040   # nosize nomove noactivate showwindow
                    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, FLAGS)
            except Exception:
                pass

    def closeEvent(self, event):
        if not self._closed_by_user:
            logger.warning("mini timer closed without the x; it will reappear")
        self._save_timer.stop()
        self._save_geometry()
        super().closeEvent(event)

    # --- behaviour ---

    def _current(self):
        for item in self._items:
            if item["key"] == self._key:
                return item
        return self._items[0] if self._items else None

    def _step(self, direction):
        if len(self._items) < 2:
            return
        here = next((i for i, item in enumerate(self._items) if item["key"] == self._key), 0)
        self._key = self._items[(here + direction) % len(self._items)]["key"]
        self.refresh()

    def _toggle_pause(self):
        item = self._current()
        if item is None:
            return
        kind, view = item["kind"], item["view"]
        if kind == "session":
            if view["isPaused"]:
                session_manager.resume_session()
                self.refresh()
            else:
                pause_reason.ask(self, self.refresh)
        elif kind == "parked":
            from qt_ui import review_tab
            review_tab.switch_to_parked(view["parkId"])             # it becomes the running one
            self._key = ("session",)
            self.refresh()
        else:
            if view.get("active"):
                (review_store.resume_active_review if view.get("isPaused") else review_store.pause_active_review)()
            else:
                if review_store.get_active_review():
                    review_store.park_active_review()               # one review at a time: the other waits
                review_store.unpark_review(view["token"])
            self.refresh()

    def _finish_review(self):
        """Finish the review: its clock stops where it is while the "How did it go?" step is open."""
        item = self._current()
        if item is None or not can_finish(item) or item["key"] in self._frozen:
            return
        key, kind, view = item["key"], item["kind"], item["view"]
        self._frozen[key] = self._clock
        from qt_ui import review_tab
        if kind == "review":
            done = review_tab.finish_review_from_card(view["token"], view["problemName"], view["elapsedSeconds"])
        else:
            done = review_tab.finish_review_for_status(view)
        if not done:
            self._frozen.pop(key, None)
        self.refresh()

    def _hint_end(self):
        item = self._current()
        if item is not None and item["kind"] == "session" and session_manager.is_block(item["view"]):
            self._end_timer()                   # it asks first, so one press is enough
            return
        self._hint = True
        self._hint_timer.start()
        self.update()

    def _clear_hint(self):
        self._hint = False
        self.update()

    def _end_timer(self):
        self._clear_hint()
        item = self._current()
        if item is None:
            return
        kind, view = item["kind"], item["view"]
        if kind == "session":
            from qt_ui import finish_card
            if finish_card.end_running():
                return
            session_manager.end_session(end_type="manual")
        elif kind == "parked":
            session_manager.end_parked_session(park_id=view["parkId"], end_type="manual")
        elif view.get("active"):
            from qt_ui import review_tab
            review_tab.finish_review_from_card(view["token"], view["problemName"], view["elapsedSeconds"])
        self._key = ("session",)
        self.refresh()

    def refresh(self):
        self._items = timers()
        item = self._current()
        if item is None:
            self._label, self._clock, self._fraction = "No session", "--:--", None
            self._can_end, self._paused, action, can_act = False, False, "Pause", False
        else:
            self._key = item["key"]
            self._index = self._items.index(item)
            (self._label, self._clock, self._fraction, action, can_act,
             self._can_end, self._paused) = describe_timer(item)
        live = {entry["key"] for entry in self._items}
        self._frozen = {key: clock for key, clock in self._frozen.items() if key in live}
        finishing = item is not None and item["key"] in self._frozen
        if finishing:
            self._clock = self._frozen[item["key"]]        # no longer counting up
            can_act = self._can_end = False
        self._show_finish = item is not None and can_finish(item)
        self._finish.setVisible(self._show_finish)
        self._finish.setEnabled(not finishing)
        self._show_task(item)
        self._button.setText(action)
        self._button.setEnabled(can_act)
        self._end.setEnabled(self._can_end)
        planned = item is not None and item["kind"] == "session" and session_manager.is_block(item["view"])
        self._end.setText("Done" if planned else "End")
        self._end.setToolTip("" if self._can_end or item is None else "Resume this review to end it")
        many = len(self._items) > 1
        self._prev.setVisible(many)
        self._next.setVisible(many)
        self._apply_theme(action in ("Resume", "Switch to this"))
        self._place_buttons()
        self.update()

    def _show_task(self, item):
        """A planned block also shows what to do; the window grows for it and shrinks back after."""
        view = item["view"] if item and item["kind"] == "session" else {}
        task = ""
        if view.get("source") == "plan":
            try:
                task = plan_inbox.current_task(view.get("eventTitle"))
            except Exception:
                logger.exception("mini timer: could not read the task")
        self._task = task
        room = TASK_HEIGHT if task else 0
        if room != self._task_room:
            height = self.height() + room - self._task_room
            self._task_room = room
            self.setMaximumHeight(MAX_SIZE[1] + room)
            self.setMinimumHeight(MIN_SIZE[1] + room)
            self.resize(self.width(), height)

    def _apply_theme(self, primary):
        """Colours come from the chosen theme (accent, sidebar, faint), and the buttons look like the cards':
        a long Pause with a small End beside it, the Resume one filled."""
        colours = theme.current_colours()
        key = (tuple(colours.items()), primary)
        if key == self._colours:
            return
        self._colours = key
        accent = colours["accent"]
        long_style = (
            "QPushButton{background:%s;color:#FFFFFF;border:none;border-radius:17px;padding:0 6px;"
            "font-size:14px;font-weight:700;}QPushButton:hover{background:%s;}"
            "QPushButton:disabled{background:rgba(255,255,255,0.08);color:rgba(255,255,255,0.35);}")
        if primary:
            self._button.setStyleSheet(long_style % (accent, theme.darken(accent, 0.12)))
        else:
            self._button.setStyleSheet(long_style % ("rgba(255,255,255,0.13)", "rgba(255,255,255,0.22)"))
        self._finish.setStyleSheet(long_style % (accent, theme.darken(accent, 0.12)))
        self._end.setStyleSheet(
            "QPushButton{background:transparent;color:#FF9AA2;border:none;border-radius:12px;padding:0;"
            "font-size:14px;font-weight:600;}QPushButton:hover{background:rgba(255,92,100,0.18);}"
            "QPushButton:disabled{color:rgba(255,255,255,0.3);background:transparent;}")
        round_style = ("QPushButton{background:rgba(255,255,255,0.07);color:rgba(255,255,255,0.75);border:none;"
                       "border-radius:12px;font-size:18px;padding-bottom:3px;}"
                       "QPushButton:hover{background:rgba(255,255,255,0.18);color:#FFFFFF;}")
        self._prev.setStyleSheet(round_style)
        self._next.setStyleSheet(round_style)
        self._close.setStyleSheet(
            "QPushButton{background:transparent;color:rgba(255,255,255,0.5);border:none;border-radius:11px;font-size:14px;}"
            "QPushButton:hover{background:rgba(255,255,255,0.14);color:#FFFFFF;}")

    def _place_buttons(self):
        height = 34
        y = self.height() - height - FOOTER - 8
        left, right = 16, self.width() - 16
        middle = self.width() / 2
        if self._show_finish:                                   # Pause and Finish side by side
            gap = 8
            each = int(min(104, (right - left - gap) / 2))
            x = int(middle - (each * 2 + gap) / 2)
            self._button.setGeometry(x, y, each, height)
            self._finish.setGeometry(x + each + gap, y, each, height)
        else:
            half = min(70, (right - left) / 2)
            self._button.setGeometry(int(middle - half), y, int(half * 2), height)
        foot = self.height() - FOOTER - 2
        self._end.move(int(middle - self._end.width() / 2), foot)
        self._prev.move(16, foot)
        self._next.move(self.width() - 16 - self._next.width(), foot)
        self._close.move(self.width() - self._close.width() - 10, 8)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_buttons()
        self._save_timer.start()

    def paintEvent(self, _event):
        colours = theme.current_colours()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colours["sidebar"]))
        painter.drawRoundedRect(self.rect(), 16, 16)

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)

        box = self._clock_rect()
        side = box.width()

        # what it is: a dot for running or stopped, then the name
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(colours["faint"]) if self._paused or not self._items else QColor(colours["accent"]))
        painter.drawEllipse(QPointF(20, 19), 4, 4)
        font = QFont(self.font())
        font.setPixelSize(14)
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(TEXT)
        room = self.width() - 32 - 40
        shown = "Double-click to end" if self._hint else self._label
        painter.drawText(QRectF(32, 8, room, 22), Qt.AlignVCenter | Qt.AlignLeft,
                         painter.fontMetrics().elidedText(shown, Qt.ElideRight, int(room)))

        if self._fraction is not None:
            width = max(4.0, side * 0.045)
            ring = box.adjusted(width / 2, width / 2, -width / 2, -width / 2)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(RING_TRACK, width))
            painter.drawEllipse(ring)
            painter.setPen(QPen(QColor(colours["accent"]), width, Qt.SolidLine, Qt.RoundCap))
            painter.drawArc(ring, 90 * 16, -int(self._fraction * 360 * 16))

        word = ("" if not self._items else "Paused" if self._paused
                else "Time left" if self._fraction is not None else "Time spent")
        word = word if side >= 110 else ""
        font.setPixelSize(max(16, int(side * (0.24 if self._fraction is not None else 0.34))))
        font.setWeight(QFont.DemiBold)
        painter.setFont(font)
        painter.setPen(TEXT)
        painter.drawText(box.translated(0, -8 if word else 0), Qt.AlignCenter, self._clock)
        if word:
            font.setPixelSize(14)
            font.setWeight(QFont.Normal)
            painter.setFont(font)
            painter.setPen(QColor(255, 255, 255, 165))
            painter.drawText(box.adjusted(0, side * 0.62, 0, 0), Qt.AlignHCenter | Qt.AlignTop, word)

        if self._task:
            card = QRectF(14, box.bottom() + 8, self.width() - 28, TASK_HEIGHT - 10)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 20))
            painter.drawRoundedRect(card, 10, 10)
            font.setPixelSize(14)
            font.setWeight(QFont.Normal)
            painter.setFont(font)
            painter.setPen(TEXT)
            inner = card.adjusted(9, 6, -9, -6)
            painter.save()
            painter.setClipRect(inner)
            painter.drawText(inner, Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap, self._task)
            painter.restore()

        if len(self._items) > 1:                        # which timer of how many: one dot each
            dot, gap = 5.0, 7.0
            total = len(self._items) * dot + (len(self._items) - 1) * gap
            x = (self.width() - total) / 2
            y = self._button.y() - 10
            painter.setPen(Qt.NoPen)
            for i in range(len(self._items)):
                painter.setBrush(TEXT if i == self._index else QColor(255, 255, 255, 70))
                painter.drawEllipse(QPointF(x + dot / 2, y), dot / 2, dot / 2)
                x += dot + gap

    def _clock_rect(self):
        """The square holding the ring and the time (also what opens QuickNote)."""
        bottom = self._button.y() - 8 - self._task_room - (14 if len(self._items) > 1 else 0)
        side = max(1.0, min(self.width() - 32, bottom - HEADER))
        return QRectF((self.width() - side) / 2, HEADER + max(0.0, (bottom - HEADER - side) / 2), side, side)

    # --- drag to move, drag an edge or corner to resize ---

    def _edges_at(self, pos):
        edges = Qt.Edge(0)
        if pos.x() <= RESIZE_MARGIN:
            edges |= Qt.LeftEdge
        elif pos.x() >= self.width() - RESIZE_MARGIN:
            edges |= Qt.RightEdge
        if pos.y() <= RESIZE_MARGIN:
            edges |= Qt.TopEdge
        elif pos.y() >= self.height() - RESIZE_MARGIN:
            edges |= Qt.BottomEdge
        return edges

    @staticmethod
    def _cursor_for(edges):
        horizontal = bool(edges & (Qt.LeftEdge | Qt.RightEdge))
        vertical = bool(edges & (Qt.TopEdge | Qt.BottomEdge))
        if horizontal and vertical:
            same_diagonal = bool(edges & Qt.LeftEdge) == bool(edges & Qt.TopEdge)
            return Qt.SizeFDiagCursor if same_diagonal else Qt.SizeBDiagCursor
        if horizontal:
            return Qt.SizeHorCursor
        if vertical:
            return Qt.SizeVerCursor
        return Qt.ArrowCursor

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        edges = self._edges_at(event.position())
        if edges:
            # Resized by hand, not startSystemResize: that hands the mouse to a native loop
            # that can run away (or hang the app) on a frameless translucent window.
            self._resize_edges = edges
            self._resize_start = (event.globalPosition(), QRect(self.geometry()))
            return
        self._drag_offset = event.globalPosition() - QPointF(self.frameGeometry().topLeft())
        self._press_point = event.globalPosition()
        self._press_on_clock = self._clock_rect().contains(event.position())
        self._dragged = False

    def _resize_to(self, global_pos):
        start_pos, start = self._resize_start
        delta = (global_pos - start_pos).toPoint()
        left, top, right, bottom = start.left(), start.top(), start.right(), start.bottom()
        min_w, min_h = self.minimumWidth(), self.minimumHeight()
        max_w, max_h = self.maximumWidth(), self.maximumHeight()
        if self._resize_edges & Qt.RightEdge:
            right = start.right() + delta.x()
        if self._resize_edges & Qt.LeftEdge:
            left = start.left() + delta.x()
        if self._resize_edges & Qt.BottomEdge:
            bottom = start.bottom() + delta.y()
        if self._resize_edges & Qt.TopEdge:
            top = start.top() + delta.y()
        width = max(min_w, min(max_w, right - left + 1))
        height = max(min_h, min(max_h, bottom - top + 1))
        if self._resize_edges & Qt.LeftEdge:
            left = start.right() + 1 - width
        if self._resize_edges & Qt.TopEdge:
            top = start.bottom() + 1 - height
        self.setGeometry(left, top, width, height)

    def mouseMoveEvent(self, event):
        if self._resize_start is not None and event.buttons() & Qt.LeftButton:
            self._resize_to(event.globalPosition())
            return
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            if (event.globalPosition() - self._press_point).manhattanLength() > CLICK_SLOP:
                self._dragged = True
            self.move((event.globalPosition() - self._drag_offset).toPoint())
        elif not event.buttons():
            edges = self._edges_at(event.position())
            if edges:
                self.setCursor(self._cursor_for(edges))
            elif self._clock_rect().contains(event.position()):
                self.setCursor(Qt.PointingHandCursor)      # click the time or the ring: QuickNote
            else:
                self.setCursor(Qt.ArrowCursor)

    def mouseReleaseEvent(self, event):
        if self._resize_start is not None:
            self._resize_start = None
            self._resize_edges = Qt.Edge(0)
            self._remember_ratio()
            self._save_timer.start()
            return
        clicked_clock = (
            self._drag_offset is not None and self._press_on_clock and not self._dragged
            and event.button() == Qt.LeftButton
        )
        self._drag_offset = None
        if clicked_clock:
            import qt_ui.quicknote as quicknote
            quicknote.open_quicknote()


_win = None


def is_open():
    """True when the mini timer is on screen and was not closed with its x (remembered across a crash)."""
    return _win is not None and not _win._closed_by_user and _win.isVisible()


def open_mini_timer():
    """Shows the one mini timer window (a second click just raises it)."""
    global _win
    if _win is None:
        _win = MiniTimer()
    _win._closed_by_user = False
    _win.refresh()
    _win.show()
    _win.raise_()
