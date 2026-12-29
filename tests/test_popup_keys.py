"""Esc and the Close shortcut shut a popup, but Esc never throws away typed text."""
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from qt_ui import popup_fit


def _popup():
    QApplication.instance() or QApplication([])
    w = QWidget()
    box = QLineEdit()
    QVBoxLayout(w).addWidget(box)
    popup_fit.add_close_keys(w)
    w.show()
    w.activateWindow()
    box.setFocus()
    QApplication.processEvents()
    return w, box


def test_escape_closes_an_untouched_popup():
    w, box = _popup()
    QTest.keyClick(box, Qt.Key_Escape)
    assert not w.isVisible()


def test_escape_keeps_typed_text_but_close_shortcut_still_closes():
    w, box = _popup()
    QTest.keyClicks(box, "half a thought")
    QTest.keyClick(box, Qt.Key_Escape)
    assert w.isVisible()
    QTest.keyClick(box, Qt.Key_W, Qt.ControlModifier)
    assert not w.isVisible()


def test_main_window_has_close_and_tab_keys():
    from PySide6.QtGui import QShortcut

    from qt_ui import main_window

    QApplication.instance() or QApplication([])

    class Stub(QWidget):
        _pages = {"home": None, "today": None}
        _show_tab = staticmethod(lambda key: None)

    w = Stub()
    main_window._MainWindow._add_keys(w)
    assert sorted(s.key().toString() for s in w.findChildren(QShortcut)) == ["Ctrl+1", "Ctrl+2", "Ctrl+W"]
