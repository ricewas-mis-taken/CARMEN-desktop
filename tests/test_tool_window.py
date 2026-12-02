import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from qt_ui import tool_window


def _app():
    return QApplication.instance() or QApplication([])


def test_mac_tool_popups_stay_visible_when_carmen_is_not_the_active_app(monkeypatch):
    _app()
    monkeypatch.setattr(sys, "platform", "darwin")
    w = QWidget(None, Qt.Tool | Qt.WindowStaysOnTopHint)
    tool_window.keep_visible(w)
    assert w.testAttribute(Qt.WA_MacAlwaysShowToolWindow)


def test_other_platforms_are_left_alone(monkeypatch):
    _app()
    monkeypatch.setattr(sys, "platform", "win32")
    w = QWidget(None, Qt.Tool)
    tool_window.keep_visible(w)
    assert not w.testAttribute(Qt.WA_MacAlwaysShowToolWindow)


def test_pause_popups_use_it():
    import inspect
    from qt_ui import pause_label, pause_reason
    for module in (pause_reason, pause_label):
        assert "tool_window.keep_visible" in inspect.getsource(module)
        assert "tool_window.bring_up" in inspect.getsource(module)
