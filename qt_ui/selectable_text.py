"""Lets you highlight and copy text in Carmen's labels (names, reasons, stats, messages).

One app-wide event filter instead of a flag on hundreds of labels: when a QLabel is first polished it
becomes mouse-selectable, unless selecting would get in the way:
- it shows a picture
- it sits on something you click (a button, or a widget with its own mouse handling, like a card or a row),
  because a selectable label swallows the press that the click needs
- it opted out with setProperty("selectable", False)
Links in rich text keep working (links stay clickable alongside selection)."""
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget

_BASE_PRESS = QWidget.mousePressEvent


def _on_something_clickable(label):
    w = label.parentWidget()
    while w is not None:
        if isinstance(w, QAbstractButton) or w.cursor().shape() == Qt.PointingHandCursor:
            return True
        if getattr(type(w), "mousePressEvent", _BASE_PRESS) is not _BASE_PRESS:
            return True
        w = w.parentWidget()
    return False


def should_select(label):
    if label.property("selectable") is False:
        return False
    if label.pixmap() is not None and not label.pixmap().isNull():
        return False
    if label.cursor().shape() == Qt.PointingHandCursor or type(label).mousePressEvent is not QLabel.mousePressEvent:
        return False
    return not _on_something_clickable(label)


def make_selectable(label):
    flags = label.textInteractionFlags() | Qt.TextSelectableByMouse
    label.setTextInteractionFlags(flags)


class _Filter(QObject):
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Polish and isinstance(obj, QLabel):
            try:
                if should_select(obj):
                    make_selectable(obj)
            except RuntimeError:            # deleted mid-polish
                pass
        return False


_filter = None


def install(app):
    global _filter
    if _filter is None:
        _filter = _Filter(app)
        app.installEventFilter(_filter)
    return _filter
