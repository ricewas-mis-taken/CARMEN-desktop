"""The Mac window rule, tested against a stand-in for the native window so nothing opens on screen."""
import sys

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QWidget

from qt_ui import mac_windows


class FakeNS:
    def __init__(self):
        self.hides_on_deactivate = True
        self.ordered_front = 0
        self.behavior = 0

    def collectionBehavior(self):
        return self.behavior

    def setCollectionBehavior_(self, value):
        self.behavior = value

    def setHidesOnDeactivate_(self, value):
        self.hides_on_deactivate = value

    def orderFrontRegardless(self):
        self.ordered_front += 1


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def fake(monkeypatch):
    windows = {}

    def ns_window(widget):
        return windows.setdefault(id(widget), FakeNS())
    monkeypatch.setattr(mac_windows, "_ns_window", ns_window)
    monkeypatch.setattr(mac_windows, "_activate_app", lambda: None, raising=False)
    return windows


def _policy():
    return mac_windows._Policy()


def _show_event(policy, widget):
    return policy.eventFilter(widget, QEvent(QEvent.Show))


def test_a_tool_window_is_told_not_to_hide_when_carmen_is_inactive(qapp, fake):
    w = QWidget(None, Qt.Tool | Qt.WindowStaysOnTopHint)
    _show_event(_policy(), w)
    ns = fake[id(w)]
    assert ns.hides_on_deactivate is False and ns.ordered_front == 1


def test_a_dialog_is_brought_to_the_front(qapp, fake):
    d = QDialog()
    _show_event(_policy(), d)
    assert fake[id(d)].ordered_front == 1


def test_overlays_that_must_not_take_focus_are_kept_visible_but_not_pulled_forward(qapp, fake):
    w = QWidget(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
    w.setAttribute(Qt.WA_ShowWithoutActivating, True)
    _show_event(_policy(), w)
    ns = fake[id(w)]
    assert ns.hides_on_deactivate is False and ns.ordered_front == 0


def test_menus_tooltips_and_child_widgets_are_left_alone(qapp, fake):
    parent = QWidget()
    child = QWidget(parent)
    menu = QMenu()
    for w in (child, menu):
        _show_event(_policy(), w)
    assert not fake


def test_the_main_window_keeps_its_own_show_logic(qapp, fake):
    class _MainWindow(QWidget):
        pass
    w = _MainWindow()
    _show_event(_policy(), w)
    assert not fake


def test_a_window_can_opt_out(qapp, fake):
    w = QDialog()
    w.setProperty("carmenNoFront", True)
    _show_event(_policy(), w)
    assert not fake


def test_install_is_a_no_op_off_a_mac(qapp, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(mac_windows, "_policy", None)
    assert mac_windows.install(qapp) is False


def test_install_hooks_the_application_on_a_mac(qapp, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mac_windows, "_policy", None)
    assert mac_windows.install(qapp) is True
    assert mac_windows.install(qapp) is False          # only once
    qapp.removeEventFilter(mac_windows._policy)
    mac_windows._policy = None


def test_floating_windows_show_on_every_space_and_over_full_screen_apps(qapp, fake):
    w = QWidget(None, Qt.Tool | Qt.WindowStaysOnTopHint)
    _show_event(_policy(), w)
    behavior = fake[id(w)].behavior
    assert behavior & mac_windows._CAN_JOIN_ALL_SPACES and behavior & mac_windows._FULL_SCREEN_AUXILIARY
    assert not behavior & mac_windows._MOVE_TO_ACTIVE_SPACE


def test_overlays_also_join_every_space(qapp, fake):
    w = QWidget(None, Qt.Tool | Qt.FramelessWindowHint)
    w.setAttribute(Qt.WA_ShowWithoutActivating, True)
    _show_event(_policy(), w)
    assert fake[id(w)].behavior & mac_windows._CAN_JOIN_ALL_SPACES


def test_dialogs_open_on_the_space_you_are_on(qapp, fake):
    d = QDialog()
    _show_event(_policy(), d)
    behavior = fake[id(d)].behavior
    assert behavior & mac_windows._MOVE_TO_ACTIVE_SPACE and not behavior & mac_windows._CAN_JOIN_ALL_SPACES


def test_popups_and_lock_warnings_open_on_the_screen_the_person_is_on(qapp, monkeypatch):
    from PySide6.QtCore import QRect
    from qt_ui import enforcer_overlay, popup_fit

    class Screen:
        def __init__(self, rect):
            self.rect = rect

        def availableGeometry(self):
            return self.rect

    second = Screen(QRect(2000, 0, 1600, 900))
    monkeypatch.setattr(popup_fit.QGuiApplication, "screenAt", staticmethod(lambda pos: second))
    assert popup_fit.current_screen() is second
    monkeypatch.setattr(enforcer_overlay, "_stack", [])
    assert enforcer_overlay._stack_targets() == {}
    w = QWidget()
    w.resize(400, 300)
    popup_fit.fit(w)
    assert 2000 <= w.x() <= 3600 - 400


def test_current_screen_falls_back_to_the_primary_screen(qapp, monkeypatch):
    from qt_ui import popup_fit
    monkeypatch.setattr(popup_fit.QGuiApplication, "screenAt", staticmethod(lambda pos: None))
    assert popup_fit.current_screen() is QApplication.primaryScreen()
