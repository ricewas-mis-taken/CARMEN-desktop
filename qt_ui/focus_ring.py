"""A ring round whatever the keyboard has focused.

Widgets here carry their own stylesheets, which override any app-wide :focus rule, and Qt's :focus
also matches after a mouse click. So the ring is its own overlay, shown only when focus arrived by
Tab, Shift+Tab or a shortcut."""
from PySide6.QtCore import QEvent, QObject, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

import theme
from qt_ui import filter_guard

_KEYBOARD = (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
_MARGIN = 3


class Ring(QWidget):
    def __init__(self, target):
        super().__init__(target.window())
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.target = target
        self.colour = theme.darken(theme.resolve(theme.load_setting())["accent"], 0.25)
        self.follow()
        self.show()
        self.raise_()

    def follow(self):
        top_left = self.target.mapTo(self.window(), self.target.rect().topLeft())
        self.setGeometry(top_left.x() - _MARGIN, top_left.y() - _MARGIN,
                         self.target.width() + 2 * _MARGIN, self.target.height() + 2 * _MARGIN)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(self.colour), 2))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)


class _Watcher(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.ring = None

    def clear(self):
        if self.ring is not None:
            try:
                self.ring.hide()
                self.ring.deleteLater()
            except RuntimeError:        # its window has already been destroyed
                pass
            self.ring = None

    def eventFilter(self, obj, event):
        if filter_guard.busy():
            return False
        with filter_guard.quiet():
            return self._filter(obj, event)

    def _filter(self, obj, event):
        kind = event.type()
        if kind not in (QEvent.FocusIn, QEvent.FocusOut, QEvent.Move, QEvent.Resize, QEvent.Hide, QEvent.Wheel):
            return False
        if not isinstance(obj, QWidget):
            return False
        if kind == QEvent.FocusIn:
            self.clear()
            if event.reason() in _KEYBOARD and not obj.isWindow():
                self.ring = Ring(obj)
        elif self.ring is not None:
            try:
                if kind == QEvent.Wheel:
                    self.clear()        # the page is scrolling out from under it
                elif obj is self.ring.target:
                    if kind in (QEvent.FocusOut, QEvent.Hide):
                        self.clear()
                    else:
                        self.ring.follow()
            except RuntimeError:
                self.ring = None
        return False


def install(app=None):
    app = app or QApplication.instance()
    if app is not None and getattr(app, "_focus_ring", None) is None:
        app._focus_ring = _Watcher(app)
        app.installEventFilter(app._focus_ring)
    return getattr(app, "_focus_ring", None)
