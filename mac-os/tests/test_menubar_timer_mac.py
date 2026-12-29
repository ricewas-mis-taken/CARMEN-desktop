"""Title and detail text for the menu-bar timer (pure functions)."""
from mac_os import menubar_timer_mac as m


def _status(**kw):
    base = {"isActive": True, "isPaused": False, "isBreak": False, "isBurnout": False,
            "secondsRemaining": 754, "startTime": None, "violationLog": [],
            "lockMode": "hard", "violationCount": 2}
    base.update(kw)
    return base


def test_idle_shows_only_the_dot():
    assert m.title_for(_status(isActive=False)) == ""


def test_timed_session_counts_down():
    assert m.title_for(_status()) == "12:34"


def test_paused_is_marked():
    assert m.title_for(_status(isPaused=True)) == "⏸ 12:34"


def test_details_list_lock_and_violations():
    assert m.detail_lines(_status()) == ["Lock mode: hard", "Violations: 2"]
    assert m.detail_lines(_status(isPaused=True))[0] == "Paused"
    assert m.detail_lines(_status(isActive=False)) == ["No active session"]


def test_summary_and_pill():
    assert m.summary_line(_status()) == "Hard lock  ·  2 violations"
    assert m.summary_line(_status(violationCount=1)) == "Hard lock  ·  1 violation"
    assert m.summary_line(_status(isActive=False)) == "Start a focus session from Carmen."
    assert m.state_pill(_status())[0] == "Live"
    assert m.state_pill(_status(isPaused=True))[0] == "Paused"
    assert m.state_pill(_status(isBreak=True))[0] == "Break"
    assert m.state_pill(_status(isActive=False)) is None


def test_panel_buttons_call_the_tray_item_directly():
    calls = []

    class Item:
        def __init__(self, text):
            self.text, self.enabled = text, True

        def __call__(self, icon):
            calls.append(self.text)

    class Menu:
        items = [Item("Open Carmen Focus"), Item("Quit")]

    class Icon:
        menu = Menu()

    timer = m.MenubarTimer.__new__(m.MenubarTimer)
    timer._icon = Icon()
    timer._menu = None
    timer._menu_action("Open")
    timer._menu_action("quit")
    assert calls == ["Open Carmen Focus", "Quit"]


SCREEN = [(0, 0, 1512, 982)]


def test_an_item_on_the_menu_bar_is_fine():
    assert m.in_menu_bar((1122, 953, 86, 24), SCREEN)
    assert m.in_menu_bar((1122, 984, 86, 24), SCREEN)          # auto-hidden bar slid up out of sight


def test_the_bottom_left_parking_spot_counts_as_lost():
    assert not m.in_menu_bar((-1, -12, 86, 24), SCREEN)        # what was seen on 2026-12-07


def test_an_item_on_a_second_screens_menu_bar_is_fine():
    assert m.in_menu_bar((2500, 1050, 86, 24), SCREEN + [(1512, 0, 1920, 1080)])


def test_one_odd_reading_does_not_replace_the_item():
    watch = m.ItemWatch()
    assert not watch.should_replace(False, 0)
    assert not watch.should_replace(True, 15)
    assert not watch.should_replace(False, 30)
    assert watch.should_replace(False, 45)


def test_it_stops_hammering_when_replacing_does_not_help():
    watch = m.ItemWatch()
    replaced = [t for t in range(0, 600, 15) if watch.should_replace(False, t)]
    assert len(replaced) == m.QUICK_ATTEMPTS
    last = replaced[-1]
    assert any(watch.should_replace(False, t) for t in (last + m.RETRY_SECONDS, last + m.RETRY_SECONDS + 15))


def test_replacing_hands_pystray_a_new_item_and_removes_the_old(monkeypatch):
    from types import SimpleNamespace

    import AppKit
    removed, calls = [], []

    class Button:
        def setTarget_(self, t):
            calls.append("target")

        def setAction_(self, a):
            calls.append("action")

    new = SimpleNamespace(button=lambda: Button())
    bar = SimpleNamespace(statusItemWithLength_=lambda n: new, removeStatusItem_=removed.append)
    monkeypatch.setattr(AppKit, "NSStatusBar", SimpleNamespace(systemStatusBar=lambda: bar))
    old = object()
    icon = SimpleNamespace(_status_item=old, _delegate=object(), _ACTION_SELECTOR=b"x", _icon_image="cached",
                           _assert_image=lambda: calls.append("image"), update_menu=lambda: calls.append("menu"))
    m.replace_status_item(icon)
    assert icon._status_item is new and removed == [old] and icon._icon_image is None
    assert calls == ["target", "action", "image", "menu"]
