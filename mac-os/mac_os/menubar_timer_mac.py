"""Live timer and control panel on the macOS menu bar dot.

Reuses the status item pystray already created (tray.py). While a session runs
the item shows its clock ("12:34", counting down for timed sessions and up for
burnout/review ones, "⏸ 12:34" while paused).

Hover: a compact card with the session, a big clock, progress, and Pause/Resume.
Click: the same card pinned open with the tray's actions underneath (Open, Mini
Timer, QuickNote, and the rarer ones), closing on a click elsewhere or Esc.
Right-click still opens the plain tray menu. Layout follows Apple's popover
guidance: the thing you came for (the time and Pause) first, actions below, no
chrome that isn't a control.

Everything runs on the Qt main thread (a QTimer), which is also the Cocoa main
thread, so AppKit calls are safe. Any failure (pystray internals changed, no
status item yet) just leaves the plain dot and its menu.
"""
import logging
import time

import objc
from AppKit import (
    NSApp,
    NSFont,
    NSMakePoint,
    NSObject,
    NSScreen,
    NSTrackingActiveAlways,
    NSTrackingArea,
    NSTrackingInVisibleRect,
    NSTrackingMouseEnteredAndExited,
)
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import qt_ui.mini_timer as mini_timer
from mac_os.panel_pause import PauseSection
import session_manager
from qt_ui.ui_kit import FAINT, INK, MUTED, NUM_CSS, ElidedLabel

REFRESH_MS = 500
HIDE_GRACE_MS = 350
_END, _END_CONFIRM, _NUCLEAR = "End session", "Click again to end", "Nuclear end…"
PINNED_GRACE_MS = 8000          # a clicked-open card waits longer before closing itself
_NONACTIVATING_PANEL = 1 << 7   # NSWindowStyleMaskNonactivatingPanel
NSImageLeft = 2
NSEventMaskLeftMouseUp = 1 << 2
NSEventMaskRightMouseUp = 1 << 4
NSEventTypeRightMouseUp = 4

BREAK_COLOR = "#2FB67C"
ACCENT = "#2D8CFF"

_PRIMARY = (
    f"QPushButton{{background:{INK};color:#FFFFFF;border:none;border-radius:12px;"
    "font-size:14px;font-weight:600;}"
    "QPushButton:hover{background:#2B3445;}"
    "QPushButton:disabled{background:#D5D9E0;color:#FFFFFF;}")
_QUIET = (
    f"QPushButton{{background:#F2F4F7;color:{INK};border:none;border-radius:10px;"
    "font-size:12.5px;font-weight:600;padding:0 10px;}"
    "QPushButton:hover{background:#E7EAF0;}")
_LINK = (
    f"QPushButton{{background:transparent;color:{MUTED};border:none;font-size:12px;padding:0;}}"
    f"QPushButton:hover{{color:{INK};text-decoration:underline;}}")


def title_for(status):
    """Text shown in the menu bar: "" when idle, else the clock (with a pause
    marker). Count-up vs count-down comes from mini_timer.describe."""
    if not status.get("isActive"):
        return ""
    _label, clock, _fraction, _can_pause = mini_timer.describe(status)
    return f"⏸ {clock}" if status.get("isPaused") else clock


def detail_lines(status):
    if not status.get("isActive"):
        return ["No active session"]
    lines = []
    if status.get("isPaused"):
        lines.append("Paused")
    elif status.get("isBreak"):
        lines.append("On a break")
    lines.append(f"Lock mode: {status.get('lockMode', '?')}")
    lines.append(f"Violations: {status.get('violationCount', 0)}")
    return lines


def summary_line(status):
    """One quiet line under the clock."""
    if not status.get("isActive"):
        return "Start a focus session from Carmen."
    count = status.get("violationCount", 0)
    plural = "violation" if count == 1 else "violations"
    return f"{str(status.get('lockMode', '')).capitalize()} lock  ·  {count} {plural}"


def state_pill(status):
    """(text, colour) for the status pill, or None when idle."""
    if not status.get("isActive"):
        return None
    if status.get("isPaused"):
        return "Paused", FAINT
    if status.get("isBreak"):
        return "Break", BREAK_COLOR
    return "Live", "#2FB67C"


class _Bar(QWidget):
    """A thin progress bar."""

    def __init__(self):
        super().__init__()
        self._fraction = 0.0
        self.setFixedHeight(6)

    def set_fraction(self, fraction):
        fraction = max(0.0, min(1.0, fraction or 0.0))
        if fraction != self._fraction:
            self._fraction = fraction
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 24))
        p.drawRoundedRect(QRectF(self.rect()), 3, 3)
        if self._fraction > 0:
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(QRectF(0, 0, self.width() * self._fraction, self.height()), 3, 3)


class _Pill(QWidget):
    """A small rounded status tag, painted directly so the corners are always round."""

    def __init__(self):
        super().__init__()
        self._text = ""
        self._color = QColor(FAINT)
        self.setFixedHeight(20)

    def set_state(self, text, color):
        self._text, self._color = text, QColor(color)
        font = self.font()
        font.setPixelSize(11)
        font.setBold(True)
        self.setFont(font)
        self.setFixedWidth(self.fontMetrics().horizontalAdvance(text) + 20)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        p.setPen(QColor("#FFFFFF"))
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignCenter, self._text)


class _Hover(NSObject):
    def initWithOwner_(self, owner):
        self = objc.super(_Hover, self).init()
        if self is None:
            return None
        self._owner = owner
        return self

    def mouseEntered_(self, _event):
        self._owner.on_enter()

    def mouseExited_(self, _event):
        pass  # leaving is detected by polling the cursor, so moving onto the card keeps it open

    def statusClicked_(self, _sender):
        self._owner.on_click()


class _NoTray:
    """The nuclear dialog was written for the tray icon; from the card there is nothing to notify or rebuild."""

    def notify(self, *args, **kwargs):
        pass

    def update_menu(self):
        pass


def open_nuclear_end():
    import tray                                    # imported late: tray imports the windows that import us
    from qt_ui import nuclear_dialog
    nuclear_dialog.open_nuclear_reason_dialog(_NoTray(), tray.format_end_summary)


def card_x(centre, width, screen_left, screen_width):
    """Left edge for the card: centred under the menu-bar item and kept on the item's own screen."""
    return max(screen_left + 4, min(centre - width // 2, screen_left + screen_width - width - 4))


class _Panel(QWidget):
    WIDTH = 296

    def __init__(self, on_action):
        super().__init__(None)
        self._on_action = on_action
        self._pinned = False
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self._apply_flags(False)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 8, 14, 20)    # room for the shadow
        self._card = QFrame()
        self._card.setObjectName("PanelCard")
        self._card.setStyleSheet(
            "QFrame#PanelCard { background: #FFFFFF; border: 1px solid #E3E6EC; border-radius: 16px; }")
        shadow = QGraphicsDropShadowEffect(self._card)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(16, 24, 40, 60))
        self._card.setGraphicsEffect(shadow)
        outer.addWidget(self._card)

        box = QVBoxLayout(self._card)
        box.setContentsMargins(18, 16, 18, 16)
        box.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        self._label = ElidedLabel("")
        self._label.setStyleSheet(f"font-size:12.5px;font-weight:600;color:{MUTED};")
        top.addWidget(self._label, 1)
        self._pill = _Pill()
        top.addWidget(self._pill, 0, Qt.AlignVCenter)
        box.addLayout(top)

        self._clock = QLabel("--:--")
        self._clock.setStyleSheet(f"{NUM_CSS}font-size:42px;color:{INK};")
        box.addWidget(self._clock)

        self._bar = _Bar()
        box.addWidget(self._bar)

        self._summary = QLabel("")
        self._summary.setStyleSheet(f"font-size:12.5px;color:{MUTED};")
        box.addWidget(self._summary)

        self._primary = QPushButton("Pause")
        self._primary.setCursor(Qt.PointingHandCursor)
        self._primary.setFixedHeight(40)
        self._primary.setStyleSheet(_PRIMARY)
        self._primary.clicked.connect(self._primary_clicked)
        box.addWidget(self._primary)

        self.pause = PauseSection()
        self.pause.changed.connect(self._after_pause_change)
        self.pause.wants_typing.connect(self.activateWindow)
        box.addWidget(self.pause)

        self.end_button = QPushButton(_END)
        self.end_button.setCursor(Qt.PointingHandCursor)
        self.end_button.setStyleSheet(_LINK)
        self.end_button.clicked.connect(self._end_clicked)
        box.addWidget(self.end_button, 0, Qt.AlignHCenter)

        # The tray's actions, shown on hover too.
        self._footer = QWidget()
        foot = QVBoxLayout(self._footer)
        foot.setContentsMargins(0, 4, 0, 0)
        foot.setSpacing(10)
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet("background:#EEF0F4;border:none;")
        foot.addWidget(rule)
        row = QHBoxLayout()
        row.setSpacing(8)
        for text, prefix in (("Open", "Open"), ("Mini timer", "Mini Timer"), ("QuickNote", "QuickNote")):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(34)
            b.setStyleSheet(_QUIET)
            b.clicked.connect(lambda _=False, p=prefix: self._act(p))
            row.addWidget(b, 1)
        foot.addLayout(row)
        links = QHBoxLayout()
        links.setSpacing(14)
        self._link_buttons = {}
        for text, prefix in (("Copy API token", "Copy API Token"), ("Sign in", "Sign in")):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(_LINK)
            b.clicked.connect(lambda _=False, p=prefix: self._act(p))
            links.addWidget(b)
            self._link_buttons[prefix] = b
        links.addStretch(1)
        quit_button = QPushButton("Quit Carmen")
        quit_button.setCursor(Qt.PointingHandCursor)
        quit_button.setStyleSheet(_LINK)
        quit_button.clicked.connect(lambda: self._act("Quit"))
        links.addWidget(quit_button)
        foot.addLayout(links)
        box.addWidget(self._footer)

        self.setFixedWidth(self.WIDTH + 28)

    def _apply_flags(self, pinned):
        # One kind of window whether hovered or clicked. It must never activate Carmen: activating the app
        # pulls the whole main window forward, so touching this card "opened Carmen".
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def keep_app_in_background(self):
        """After showing: mark the native panel non-activating, so clicks in it leave the front app in front."""
        try:
            import objc
            from ctypes import c_void_p
            window = objc.objc_object(c_void_p=c_void_p(int(self.winId()))).window()
            window.setStyleMask_(window.styleMask() | _NONACTIVATING_PANEL)
            window.setHidesOnDeactivate_(False)
        except Exception:
            logging.getLogger(__name__).debug("could not make the card non-activating", exc_info=True)

    def _end_clicked(self):
        """A hard lock only ends through Nuclear End, which asks for a reason. A soft lock takes two clicks,
        like the mini timer's End: one slip must not throw a session away."""
        if session_manager.get_status().get("lockMode") == "hard":
            self.hide()
            open_nuclear_end()
            return
        if self.end_button.text() == _END:
            self.end_button.setText(_END_CONFIRM)
            return
        self.end_button.setText(_END)
        session_manager.end_session(end_type="manual")
        self._after_pause_change()

    def _after_pause_change(self):
        self.refresh()
        self.adjustSize()

    def _act(self, prefix):
        self.hide()
        self._on_action(prefix)

    def _primary_clicked(self):
        status = session_manager.get_status()
        if not status.get("isActive"):
            self._act("Open")
            return
        if status["isPaused"]:
            session_manager.resume_session()          # an unnamed pause is then asked about, as everywhere
        else:
            session_manager.pause_session("later")    # asked what it was before or when you resume
        self._after_pause_change()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
            return
        super().keyPressEvent(event)

    def present(self, pinned):
        """(Re)shows the card in hover or pinned form; the caller positions it."""
        self.hide()
        self._pinned = pinned
        self._apply_flags(pinned)
        self.pause.reset()
        self.end_button.setText(_END)
        self.refresh()
        self.adjustSize()

    @property
    def pinned(self):
        return self._pinned

    def refresh(self):
        status = session_manager.get_status()
        label, clock, fraction, can_pause = mini_timer.describe(status)
        self._label.setText(label)
        self._clock.setText(clock)
        self._bar.setVisible(status.get("isActive") and fraction is not None)
        self._bar.set_fraction(fraction)
        self._summary.setText(summary_line(status))
        pill = state_pill(status)
        if pill is None:
            self._pill.hide()
        else:
            text, color = pill
            self._pill.set_state(text, color)
            self._pill.show()
        # Idle: no big button. "Open" below is the one way into the main window.
        self._primary.setVisible(bool(status.get("isActive")))
        self.pause.refresh(status)
        self.end_button.setVisible(bool(status.get("isActive")))
        if status.get("lockMode") == "hard":
            self.end_button.setText(_NUCLEAR)
        elif self.end_button.text() == _NUCLEAR:
            self.end_button.setText(_END)
        if status.get("isActive"):
            self._primary.setText("Resume" if status.get("isPaused") else "Pause")
            self._primary.setEnabled(can_pause)

    def set_available(self, titles):
        """Hides footer links the tray menu does not currently offer."""
        for prefix, b in self._link_buttons.items():
            b.setVisible(any(t.lower().startswith(prefix.lower()) for t in titles))


# macOS sometimes parks a status item off the menu bar (seen: bottom-left corner) while the app keeps running,
# so the dot is simply gone. The item is checked now and then and replaced when that happens.
CHECK_SECONDS = 15
BAD_CHECKS_BEFORE_REPLACING = 2     # one odd reading (a screen change, waking up) is not enough
QUICK_ATTEMPTS = 3                  # then only every RETRY_SECONDS: if it was switched off in System Settings,
RETRY_SECONDS = 600                 # replacing it can't help and must not loop
_BAR_SLACK = 40


def in_menu_bar(window, screens):
    """window and screens are (x, y, width, height) in Cocoa coordinates (y grows upwards). True when the
    item's window sits along the top of some screen. Above the top counts too: an auto-hidden menu bar
    slides up out of sight."""
    x, y, w, h = window
    mid_x, mid_y = x + w / 2, y + h / 2
    return any(sx <= mid_x <= sx + sw and mid_y >= sy + sh - _BAR_SLACK for sx, sy, sw, sh in screens)


class ItemWatch:
    """Decides when to replace a lost status item. No AppKit here so it can be tested."""

    def __init__(self):
        self.bad = 0
        self.attempts = 0
        self.last_attempt = None

    def should_replace(self, visible_in_bar, now):
        if visible_in_bar:
            self.bad = self.attempts = 0
            self.last_attempt = None
            return False
        self.bad += 1
        if self.bad < BAD_CHECKS_BEFORE_REPLACING:
            return False
        if self.attempts >= QUICK_ATTEMPTS and now - self.last_attempt < RETRY_SECONDS:
            return False
        self.attempts += 1
        self.last_attempt = now
        self.bad = 0
        return True


def _rect(frame):
    return (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)


def replace_status_item(icon):
    """Gives pystray's icon a brand new NSStatusItem (what restarting the app does) and removes the old one."""
    from AppKit import NSStatusBar, NSVariableStatusItemLength
    bar = NSStatusBar.systemStatusBar()
    old = icon._status_item
    new = bar.statusItemWithLength_(NSVariableStatusItemLength)
    new.button().setTarget_(icon._delegate)
    new.button().setAction_(icon._ACTION_SELECTOR)
    icon._status_item = new
    icon._icon_image = None              # pystray caches the image it already set
    icon._assert_image()
    icon.update_menu()
    bar.removeStatusItem_(old)


class MenubarTimer:
    def __init__(self, icon):
        self._watch = ItemWatch()
        self._next_check = time.monotonic() + CHECK_SECONDS
        self._icon = icon
        self._button = None
        self._hover = None
        self._menu = None
        self._panel = _Panel(self._menu_action)
        self._elapsed_outside = 0
        self._timer = QTimer()
        self._timer.timeout.connect(self._tick)
        self._timer.start(REFRESH_MS)
        self._leave_timer = QTimer()
        self._leave_timer.timeout.connect(self._check_leave)

    def _status_item(self):
        return getattr(self._icon, "_status_item", None)

    def _attach(self, item):
        button = item.button()
        self._button = button
        button.setImagePosition_(NSImageLeft)
        button.setToolTip_(None)
        try:
            button.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(13, 0.0))
        except Exception:
            pass
        self._hover = _Hover.alloc().initWithOwner_(self)
        area = NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            button.bounds(),
            NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect,
            self._hover,
            None,
        )
        button.addTrackingArea_(area)
        button.setTarget_(self._hover)
        button.setAction_(b"statusClicked:")
        button.sendActionOn_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp)

    def _steal_menu(self, item):
        """pystray attaches its menu to the item (and again on every update), which
        would make a click open it. Keep it for right-click and for the panel's
        buttons, and leave the item menu-less so a click reaches us."""
        menu = item.menu()
        if menu is not None:
            self._menu = menu
            item.setMenu_(None)
            self._panel.set_available(
                [str(menu.itemAtIndex_(i).title()) for i in range(menu.numberOfItems())])

    def _tick(self):
        try:
            item = self._status_item()
            if item is None or item.button() is None:
                return
            if self._button is None:
                self._attach(item)
            elif time.monotonic() >= self._next_check:
                self._next_check = time.monotonic() + CHECK_SECONDS
                if self._check_item(item):
                    return                    # a new item: the next tick attaches to it
            self._steal_menu(item)
            status = session_manager.get_status()
            title = title_for(status)
            text = f" {title}" if title else ""
            if str(self._button.title()) != text:      # rewriting the same title still redraws the menu bar
                self._button.setTitle_(text)
            if self._panel.isVisible():
                self._panel.refresh()
        except Exception:
            pass

    def _check_item(self, item):
        """Replaces the item if macOS has dropped it off the menu bar. True when it was replaced."""
        window = item.button().window()
        screens = [_rect(screen.frame()) for screen in NSScreen.screens()]
        if window is None or not screens:
            return False
        if not self._watch.should_replace(in_menu_bar(_rect(window.frame()), screens), time.monotonic()):
            return False
        logging.getLogger(__name__).warning("menu-bar item was off the menu bar at %s; replacing it",
                                            _rect(window.frame()))
        replace_status_item(self._icon)
        self._button = self._hover = self._menu = None
        return True

    def _run_tray_item(self, prefix):
        """Calls the pystray menu item directly. The native NSMenu kept from pystray goes stale each
        time pystray rebuilds the menu (its item targets are released), so replaying it did nothing."""
        try:
            for item in self._icon.menu.items:
                if str(item.text).lower().startswith(prefix.lower()):
                    if item.enabled:
                        item(self._icon)
                    return True
        except Exception:
            return False
        return False

    def _menu_action(self, prefix):
        """Runs the tray menu item whose title starts with `prefix` (so the panel's
        buttons do exactly what the menu does, Quit included)."""
        if self._run_tray_item(prefix):
            return
        menu = self._menu
        if menu is None:
            return
        for i in range(menu.numberOfItems()):
            if str(menu.itemAtIndex_(i).title()).lower().startswith(prefix.lower()):
                menu.performActionForItemAtIndex_(i)
                return

    def on_click(self):
        try:
            event = NSApp().currentEvent()
            if event is not None and event.type() == NSEventTypeRightMouseUp and self._menu is not None:
                self._panel.hide()
                self._leave_timer.stop()
                self._menu.popUpMenuPositioningItem_atLocation_inView_(
                    None, NSMakePoint(0, self._button.bounds().size.height + 6), self._button)
                return
            if self._panel.isVisible() and self._panel.pinned:
                self._panel.hide()
                return
            self._leave_timer.stop()
            self._panel.present(pinned=True)
            self._place()
            self._panel.show()
            self._panel.keep_app_in_background()
            self._panel.raise_()
            self._elapsed_outside = 0
            self._leave_timer.start(100)
        except Exception:
            pass

    def on_enter(self):
        try:
            if self._panel.isVisible():
                return
            self._panel.present(pinned=False)
            self._place()
            self._panel.show()
            self._panel.keep_app_in_background()
            self._elapsed_outside = 0
            self._leave_timer.start(100)
        except Exception:
            pass

    def _button_rect(self):
        """(left, top, width, height) of the status item in Qt's top-left screen space."""
        frame = self._button.window().frame()
        screen_h = NSScreen.screens()[0].frame().size.height
        return (
            int(frame.origin.x),
            int(screen_h - frame.origin.y - frame.size.height),
            int(frame.size.width),
            int(frame.size.height),
        )

    def _place(self):
        left, top, width, height = self._button_rect()
        centre = left + width // 2
        screen_left, screen_width = 0, int(NSScreen.screens()[0].frame().size.width)
        for screen in NSScreen.screens():          # x is the same in Cocoa and Qt coordinates
            x, _y, w, _h = _rect(screen.frame())
            if x <= centre < x + w:
                screen_left, screen_width = int(x), int(w)
                break
        self._panel.move(card_x(centre, self._panel.width(), screen_left, screen_width), top + height - 6)

    def _check_leave(self):
        pos = QCursor.pos()
        left, top, width, height = self._button_rect()
        in_button = left <= pos.x() <= left + width and top <= pos.y() <= top + height + 2
        in_card = self._panel.geometry().adjusted(-6, -6, 6, 6).contains(pos)
        if in_button or in_card:
            self._elapsed_outside = 0
            return
        self._elapsed_outside += 100
        if self._elapsed_outside >= (PINNED_GRACE_MS if self._panel.pinned else HIDE_GRACE_MS):
            if self._panel.pause.note.hasFocus() and self._panel.pause.note.text():
                return                    # half-typed: don't take it away
            self._panel.hide()
            self._leave_timer.stop()


def install(icon):
    """Starts the menu-bar timer for pystray `icon`; returns it (keep a reference)."""
    return MenubarTimer(icon)
