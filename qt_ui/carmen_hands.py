"""Carmen's own windows for hands.py: what is on them as a numbered list, and pressing and typing by number. Runs on the
window thread."""
from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox, QLabel, QLineEdit,
                               QListWidget, QPlainTextEdit, QScrollBar, QTabBar, QTextEdit, QWidget)

ASKS = "Claude asks first"                       # only he answers these
_NOT_ITS_OWN = ("VoiceTab", "CoachCard", "HandsStrip", "WorkPanel", "VoiceDots", "MissionCard")          # its microphone switches, its own chat, its own Stop
MOST = 220
_seen = []                                       # [(widget, index inside it or None)]


def _windows():
    modal = QApplication.activeModalWidget()
    if modal is not None and modal.windowTitle() != ASKS:
        return [modal]
    return [w for w in QApplication.topLevelWidgets()
            if w.isVisible() and type(w).__name__ not in _NOT_ITS_OWN and w.windowTitle() != ASKS and w.width() > 30]


def _hand_made(w):
    """A widget of ours that reacts to a click without being a button."""
    return not w.isWindow() and any(("mousePressEvent" in k.__dict__ or "mouseReleaseEvent" in k.__dict__)
                                    for k in type(w).__mro__ if k.__module__.split(".")[0] not in ("PySide6", "Shiboken", "shiboken6", "builtins"))


def _name(w):
    words = ""
    if isinstance(w, QAbstractButton):
        words = w.text().replace("&", "")
    words = words or w.accessibleName() or w.toolTip()
    if not words and isinstance(w, (QLineEdit, QPlainTextEdit, QTextEdit)):
        words = w.placeholderText()
    if not words and not isinstance(w, QAbstractButton):
        words = " ".join(x.text() for x in w.findChildren(QLabel) if x.isVisibleTo(w) and x.textFormat() != Qt.RichText)
    return " ".join(words.split())[:120]


def _field(w):
    """The words in front of a field that has no name of its own."""
    parent = w.parentWidget()
    before = ""
    for x in parent.findChildren(QLabel, options=Qt.FindDirectChildrenOnly) if parent else ():
        if x.isVisible() and (x.y(), x.x()) <= (w.y() + w.height() // 2, w.x()):
            before = x.text()
    return " ".join(before.split())[:80]


def _describe(w):
    """[(index, line)] for a widget he can use, [] for one that is only there."""
    off = "" if w.isEnabled() else ", off"
    if isinstance(w, QScrollBar) or isinstance(w.parentWidget(), (QAbstractSpinBox, QComboBox)):
        return []
    if isinstance(w, QAbstractButton):
        state = (", on" if w.isChecked() else ", not on") if w.isCheckable() else ""
        return [(None, f"button: {_name(w) or '(no name)'}{state}{off}")]
    if isinstance(w, QTabBar):
        return [(i, f"tab: {w.tabText(i)}{', open' if i == w.currentIndex() else ''}") for i in range(w.count())]
    if isinstance(w, QListWidget):
        return [(i, f"item: {w.item(i).text()[:120]}") for i in range(min(w.count(), 60))]
    if isinstance(w, QComboBox):
        choices = ", ".join(w.itemText(i) for i in range(min(w.count(), 20)))
        return [(None, f"choice: {_name(w) or _field(w)} = \"{w.currentText()}\" (of {choices}){off}")]
    if isinstance(w, QAbstractSpinBox):
        return [(None, f"field: {_name(w) or _field(w)} = \"{w.text()}\"{off}")]
    if isinstance(w, QAbstractSlider):
        return [(None, f"slider: {_name(w) or _field(w)} = {w.value()} ({w.minimum()} to {w.maximum()}){off}")]
    if isinstance(w, QLineEdit):
        value = "password" if w.echoMode() != QLineEdit.Normal else f"\"{w.text()[:200]}\""
        return [(None, f"field: {_name(w) or _field(w)} = {value}{off}")]
    if isinstance(w, (QPlainTextEdit, QTextEdit)):
        return [(None, f"text box: {_name(w) or _field(w)} = \"{' '.join(w.toPlainText().split())[:300]}\""
                       f"{', read only' if w.isReadOnly() else ''}{off}")]
    if _hand_made(w) and w.isEnabled():
        return [(None, f"clickable: {_name(w) or type(w).__name__.strip('_')}")]
    return []


def _off_limits(w):
    """The Carmen tab: its switches are his, whatever window they sit in."""
    while w is not None:
        if type(w).__name__ in _NOT_ITS_OWN:
            return True
        w = w.parentWidget()
    return False


def look(find=""):
    _seen.clear()
    lines, find = [], find.lower()
    for window in _windows():
        lines.append(f"## {window.windowTitle() or type(window).__name__.strip('_')}")
        told = set()
        for w in [window] + window.findChildren(QWidget):
            if len(lines) >= MOST:
                lines.append("(there is more: look again with find)")
                break
            if w.window() is not window or not w.isVisible() or _off_limits(w):
                continue
            if isinstance(w, QLabel) and not _hand_made(w):
                words = " ".join(w.text().split())
                if words and "<" not in words and words not in told and find in words.lower() and not _inside_clickable(w):
                    lines.append(words[:300])
                    told.add(words)
                continue
            for index, line in _describe(w):
                if find in line.lower():
                    _seen.append((w, index))
                    lines.append(f"[{len(_seen)}] {line}")
    return "\n".join(lines) or "No window of Carmen is open. open_page opens one."


def _inside_clickable(w):
    parent = w.parentWidget()
    while parent is not None and not parent.isWindow():
        if isinstance(parent, QAbstractButton) or (_hand_made(parent) and not parent.findChildren(QAbstractButton)):
            return True
        parent = parent.parentWidget()
    return False


def _get(n):
    import shiboken6
    if not 1 <= n <= len(_seen):
        raise ValueError("look at Carmen first")
    w, index = _seen[n - 1]
    if not shiboken6.isValid(w) or not w.isVisible():
        raise ValueError("that is gone. Look again")
    if w.window() not in _windows():
        raise ValueError("another window of Carmen is waiting for an answer first")
    if not w.isEnabled():
        raise ValueError("that is switched off right now")
    return w, index


def about(n):
    """(name, name of the field, whether it is a real button)."""
    w, index = _get(n)
    if isinstance(w, QTabBar):
        return f"the {w.tabText(index)} tab", "", False
    if isinstance(w, QListWidget):
        return f"the item {w.item(index).text()[:60]}" if w.item(index) else "", "", False
    if isinstance(w, QAbstractButton):
        return _name(w), "", True
    if isinstance(w, (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, QAbstractSlider, QComboBox)):
        return "", _name(w) or _field(w) or "the field", False
    return _name(w), "", False


def press(n):
    """Pressed a moment later: a button may open a window that waits, and Claude has to be able to answer that one."""
    w, index = _get(n)

    def go():
        import shiboken6
        if not shiboken6.isValid(w):
            return
        if isinstance(w, QTabBar):
            w.setCurrentIndex(index)
        elif isinstance(w, QListWidget):
            w.setCurrentRow(index)
            w.itemClicked.emit(w.item(index))
        elif isinstance(w, QAbstractButton):
            w.click()
        else:
            at = QPoint(w.width() // 2, w.height() // 2)
            for kind, held in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
                if shiboken6.isValid(w):
                    QApplication.sendEvent(w, QMouseEvent(kind, at, w.mapToGlobal(at), Qt.LeftButton, held, Qt.NoModifier))
    if isinstance(w, (QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, QAbstractSlider, QComboBox)):
        raise ValueError("type into that one")
    QTimer.singleShot(0, go)


def write(n, text, enter=False):
    w, _index = _get(n)
    if isinstance(w, QComboBox):
        at = w.findText(text, Qt.MatchFixedString)
        if at < 0:
            raise ValueError(f"{text} is not one of the choices")
        w.setCurrentIndex(at)
        w.activated.emit(at)
        return
    if isinstance(w, QAbstractSlider):
        w.setValue(int(float(text)))
        return
    if isinstance(w, QAbstractSpinBox):
        w.findChild(QLineEdit).setText(text)
        w.interpretText()
        w.editingFinished.emit()
        return
    if isinstance(w, QLineEdit):
        if w.echoMode() != QLineEdit.Normal:
            raise ValueError("I don't type passwords")
        if w.isReadOnly():
            raise ValueError("that can't be changed")
        w.selectAll()
        w.insert(text) if text else w.del_()
        if not enter:
            w.editingFinished.emit()
    elif isinstance(w, (QPlainTextEdit, QTextEdit)):
        if w.isReadOnly():
            raise ValueError("that can't be changed")
        w.selectAll()
        w.insertPlainText(text)
    else:
        raise ValueError("that is not something to type into")
    if enter:
        QTimer.singleShot(0, lambda: QApplication.sendEvent(w, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "\r")))
