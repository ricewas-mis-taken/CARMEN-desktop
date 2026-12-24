"""The menu-bar card, built offscreen: everything is there on hover, pausing asks the same questions, and the
card never activates the app."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

import session_manager


@pytest.fixture
def panel(isolate_state):
    QApplication.instance() or QApplication([])
    from mac_os import menubar_timer_mac as m
    acted = []
    card = m._Panel(acted.append)
    card.acted = acted
    return card


def _show(card, pinned=False):
    card.present(pinned=pinned)


def _start(mode="soft"):
    session_manager.start_session(25, mode, [], [])


def _texts(card):
    return [b.text() for b in card.findChildren(QPushButton) if b.isVisibleTo(card)]


def test_hovering_shows_every_option(panel):
    _start()
    _show(panel, pinned=False)
    shown = _texts(panel)
    for wanted in ("Pause", "Break", "Long break", "Interrupted", "Stuck", "Checking something",
                   "End session", "Open", "Mini timer", "QuickNote", "Quit Carmen"):
        assert wanted in shown


def test_the_card_never_activates_carmen(panel):
    _show(panel, pinned=True)
    assert panel.testAttribute(Qt.WA_ShowWithoutActivating)
    assert (panel.windowFlags() & Qt.WindowType_Mask) == Qt.Tool


def test_nothing_but_open_leads_to_the_main_window_when_idle(panel):
    _show(panel)
    assert "Start a session" not in _texts(panel) and "Open" in _texts(panel)
    assert panel.acted == []


def test_one_tap_pauses_with_that_reason(panel):
    _start()
    _show(panel)
    panel.pause.reasons["break"].click()
    status = session_manager.get_status()
    assert status["isPaused"] and status["violationLog"][-1]["pauseReason"] == "break"


def test_a_long_break_asks_how_long_and_checking_asks_what(panel):
    _start()
    _show(panel)
    panel.pause.reasons["long_break"].click()
    assert not session_manager.get_status()["isPaused"]
    panel.pause.minutes[30].click()
    assert session_manager.get_status()["violationLog"][-1]["pauseMinutes"] == 30
    session_manager.resume_session()
    panel.refresh()
    panel.pause.reasons["checking"].click()
    panel.pause.note.returnPressed.emit()                      # nothing typed: no pause yet
    assert not session_manager.get_status()["isPaused"]
    panel.pause.note.setText("group chat")
    panel.pause.note.returnPressed.emit()
    assert session_manager.get_status()["violationLog"][-1]["pauseReason"] == "checking"


def test_a_plain_pause_is_asked_about_before_resuming(panel):
    _start()
    _show(panel)
    panel._primary.click()
    assert session_manager.get_status()["isPaused"]
    assert panel.pause.answers["interrupted"].isVisibleTo(panel)
    panel.pause.answers["interrupted"].click()
    status = session_manager.get_status()
    assert not status["isPaused"]
    assert [m["pauseReason"] for m in status["violationLog"] if m["kind"] == "pause"] == ["interrupted"]
    assert session_manager.pop_pending_label() is None         # already answered: no popup afterwards


def test_ending_takes_two_clicks(panel):
    _start()
    _show(panel)
    panel.end_button.click()
    assert session_manager.get_status()["isActive"]
    panel.end_button.click()
    assert not session_manager.get_status()["isActive"]


def test_a_hard_lock_only_ends_through_nuclear_end(panel, monkeypatch):
    from mac_os import menubar_timer_mac as m
    opened = []
    monkeypatch.setattr(m, "open_nuclear_end", lambda: opened.append(True))
    _start("hard")
    _show(panel)
    assert panel.end_button.text() == "Nuclear end…"
    panel.end_button.click()
    panel.end_button.click()
    assert opened and session_manager.get_status()["isActive"]
