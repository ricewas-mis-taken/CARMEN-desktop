"""Three dots while it works, a bar that moves with his voice."""
import time

import pytest

import hands
import voice
import voice_worker


def test_the_bar_is_for_him_talking_to_it_only():
    told, asked = [], []
    m = voice_worker.Meter(lambda **w: told.append(w["level"]))

    def talk(pieces, sure=False, him=True):
        for _ in range(pieces):
            m.piece(True, 0.05, sure, lambda: asked.append(1) or him)
        m.piece(False, 0.001, sure, None)
    talk(40, him=False)
    assert told == [] and len(asked) == 1                  # somebody else
    talk(10)
    assert told == []                                      # too short to tell who it was
    talk(40)
    assert told[-1] == 0 and 0.4 < told[0] < 0.5
    told.clear()
    talk(6, sure=True)                                     # right after the name: at once
    assert len(told) == 4 and told[-1] == 0


@pytest.fixture
def dots(qtbot, monkeypatch):
    from qt_ui import voice_dots
    monkeypatch.setattr(voice, "_state", {**voice._state, "working": 0, "speaking": 0, "asked": False, "level": 0.0, "level_at": 0.0})
    monkeypatch.setattr(voice, "in_call", lambda: False)
    monkeypatch.setattr(hands, "doing", "")
    w = voice_dots.VoiceDots()
    qtbot.addWidget(w)
    return w


def test_dots_while_it_works_waves_when_it_talks_and_then_gone(dots, qtbot, monkeypatch):
    qtbot.wait(120)
    assert not dots.isVisible()
    with voice.at_work():
        qtbot.waitUntil(lambda: dots.isVisible() and dots._dots > 0.9)
        dots.grab()
        monkeypatch.setitem(voice._state, "speaking", 1)
        qtbot.waitUntil(lambda: dots._talk > 0.9 and dots._dots < 0.1, timeout=3000)
        dots.grab()
    monkeypatch.setitem(voice._state, "speaking", 0)
    qtbot.waitUntil(lambda: not dots.isVisible(), timeout=3000)
    assert voice._state["working"] == 0


def test_the_bar_moves_with_his_voice_and_hides_in_a_call(dots, qtbot, monkeypatch):
    voice._event({"level": 0.9})
    qtbot.waitUntil(lambda: dots._bar > 0.5 and max(dots._heights) > 0.3)
    dots.grab()
    voice._event({"level": 0})
    qtbot.waitUntil(lambda: not dots.isVisible(), timeout=3000)
    monkeypatch.setattr(voice, "in_call", lambda: True)
    voice._event({"level": 0.9})
    assert voice.hears() == 0


def test_a_level_that_stops_coming_ends_by_itself(dots):
    voice._event({"level": 0.5})
    assert voice.hears() == 0.5
    voice._state["level_at"] = time.monotonic() - 1
    assert voice.hears() == 0.0
