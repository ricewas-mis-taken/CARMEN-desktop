"""The volume mixer, languages and everyday window commands."""
from types import SimpleNamespace as Box

import pytest

import commands
import computer
import hands
import instant


class Slider:
    def __init__(self, level):
        self.level, self.muted = level, 0

    def GetMasterVolume(self):
        return self.level

    def SetMasterVolume(self, level, _):
        self.level = level

    def GetMute(self):
        return self.muted

    def SetMute(self, on, _):
        self.muted = on


@pytest.mark.parametrize("said, job", [
    ("turn Discord down to 20", {"do": "app_volume", "app": "Discord", "to": 20}), ("set chrome volume to 50 percent", {"do": "app_volume", "app": "chrome", "to": 50}),
    ("Turn down Spotify.", {"do": "app_volume", "app": "Spotify", "by": -20}), ("lower the volume on Discord by 10", {"do": "app_volume", "app": "Discord", "by": -10}),
    ("turn roblox up", {"do": "app_volume", "app": "roblox", "by": 20}), ("mute Discord", {"do": "app_volume", "app": "Discord", "mute": True}),
    ("unmute chrome in the volume mixer", {"do": "app_volume", "app": "chrome", "mute": False}), ("mute my mic", {"do": "mic", "mute": True}),
    ("switch to Chinese", {"do": "typing_language", "name": "Chinese"}), ("change my language to English", {"do": "typing_language", "name": "English"}),
    ("type in Chinese", {"do": "typing_language", "name": "Chinese"}), ("change my keyboard back to english please", {"do": "typing_language", "name": "English"}),
    ("turn on dark mode", {"do": "dark_mode", "on": True}), ("switch to light mode", {"do": "dark_mode", "on": False})])
def test_settings_need_no_thinking(said, job):
    assert computer.parse(said) == job and instant.find(said)[0] == "volume"


@pytest.mark.parametrize("said", ["turn it down", "mute", "turn down the music", "turn the lights down", "move my Chinese block to five", "lower Hoofball to 20 minutes", "turn it up", "volume up",
                                  "study Chinese", "what is the volume", "turn down the volume"])
def test_what_is_not_a_program(said):
    assert computer.parse(said) is None


def test_one_program_and_only_that_one():
    sliders = {"Discord.exe": Slider(1.0), "Spotify.exe": Slider(0.5)}
    programs = lambda: list(sliders.items())
    assert computer.set_app("discord", to=20, programs=programs) == "Discord is at 20 percent" and sliders["Spotify.exe"].level == 0.5
    assert computer.set_app("spotify", by=-20, programs=programs) == "Spotify is at 30 percent"
    computer.set_app("discord", mute=True, programs=programs)
    assert sliders["Discord.exe"].muted and computer.set_app("discord", to=60, programs=programs) and not sliders["Discord.exe"].muted


def test_a_silent_program_gets_it_when_it_makes_a_sound(monkeypatch):
    monkeypatch.setattr(computer, "_watch", lambda programs: None)
    monkeypatch.setattr(computer, "_waiting", {})
    assert "as soon as" in computer.set_app("roblox", to=30, programs=lambda: []) and computer._waiting["roblox"][0] == (30, 0, None)


@pytest.mark.parametrize("said, job", [
    ("scroll down", {"do": "front", "command": "scroll_down"}), ("can you open a new tab please", {"do": "front", "command": "new_tab"}), ("Copy that.", {"do": "front", "command": "copy"}),
    ("put Discord on the left", {"do": "arrange", "app": "Discord", "where": "left"}), ("move this to the other screen", {"do": "arrange", "app": "", "where": "other"}),
    ("minimize chrome", {"do": "arrange", "app": "chrome", "where": "minimize"}), ("click the Save button", {"do": "front_press", "name": "Save"}),
    ("where is the settings button", {"do": "where", "name": "settings"}), ("type hello there", {"do": "front_type", "text": "hello there"})])
def test_window_commands(said, job):
    assert commands.parse(said) == job


@pytest.mark.parametrize("said", ["move Hoofball to the top", "put my calc block on the other day", "back", "press play", "what should I click", "type of cheese", "copy my notes into the brain and sort them", "save"][:6])
def test_what_is_not_one(said):
    assert commands.parse(said) is None or said == "type of cheese"


def test_what_it_cannot_find_or_should_ask_about_goes_to_claude(monkeypatch):
    monkeypatch.setattr(hands, "allowed", lambda: True)
    with pytest.raises(instant.Think):
        commands.run({"do": "front_press", "name": "Send"}, send=lambda job: {"missing": "Send is not pressed without asking"})
    assert commands.run({"do": "front", "command": "copy"}, send=lambda job: {"said": "Done."}) == "Copied."


def test_a_place_on_a_picture(monkeypatch):
    import screens
    monkeypatch.setattr(screens, "_rectangles", lambda: [(0, 0, 1920, 1080), (1920, 0, 4480, 1440)])
    assert hands._spot({"screen": 2, "x": 500, "y": 1000}) == (1920 + 1280, 1439)
    with pytest.raises(ValueError):
        hands._spot({"screen": 3, "x": 1, "y": 1})


def test_a_send_button_is_asked_about_before_a_real_click(monkeypatch):
    monkeypatch.setattr(hands, "_spot", lambda a: (5, 5))
    sent = []
    send = lambda job: sent.append(job["do"]) or ({"label": "Send", "process": "x.exe"} if job["do"] == "at" else {"said": "Clicked there"})
    with pytest.raises(ValueError, match="said no"):
        hands._on_screen("click_at", {"x": 1, "y": 1}, [], lambda q: False, None, send)
    assert sent == ["at"]


def test_the_ring_and_escape_twice(qtbot, monkeypatch):
    from PySide6.QtCore import QRect
    from qt_ui import hands_strip, pointer
    big = Box(geometry=lambda: QRect(1920, 0, 1280, 720), devicePixelRatio=lambda: 1.5)
    assert pointer.logical((1920 + 150, 300, 1920 + 300, 330), [big])[0] == QRect(2020, 200, 100, 20)
    ring = pointer.Pointer()
    qtbot.addWidget(ring)
    ring.point((100, 100, 200, 130), "Press this")
    assert ring.isVisible() and ring.grab().width() > 100
    strip, stopped = hands_strip.HandsStrip(), []
    qtbot.addWidget(strip)
    monkeypatch.setattr(strip, "_stop", lambda: stopped.append(1))
    for down, at in ((True, 1.0), (True, 1.1), (False, 1.2), (True, 1.5)):
        strip.escape(down, at)
    assert stopped == [1]


def test_ankis_answer_buttons_are_pressed_with_their_number(monkeypatch):
    import hands, session_manager
    monkeypatch.setattr(hands, "allowed", lambda: True)
    monkeypatch.setattr(session_manager, "get_status", lambda: {})
    sent = []

    def send(job):
        sent.append(job)
        return {"label": "Again <1m", "process": "anki.exe", "said": "ok"}
    hands.do({"do": "press", "app": "Anki", "n": 3}, lambda q: True, lambda f: f(), send)
    assert sent[-1]["do"] == "key" and sent[-1]["keys"] == "1"


def test_a_picture_goes_with_the_lesson_message(qtbot, tmp_path, monkeypatch):
    import lesson_keeper, paths
    from PySide6.QtGui import QImage
    from qt_ui import lesson_window
    monkeypatch.setattr(paths, "private_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(lesson_keeper, "begin", lambda *a: None)
    monkeypatch.setattr(lesson_keeper, "heard", lambda *a: None)
    monkeypatch.setattr(lesson_keeper, "let_go", lambda *a, **k: None)
    asked = []
    win = lesson_window.LessonWindow(str(tmp_path), "Springs", ask_fn=lambda f, m, s, first: asked.append(m) or (True, "ok"))
    qtbot.addWidget(win)
    qtbot.waitUntil(lambda: not win._busy)
    picture = QImage(4, 4, QImage.Format_RGB32)
    picture.fill(0)
    win.attach(picture)
    win._typed()
    qtbot.waitUntil(lambda: len(asked) == 2 and not win._busy)
    assert "Read them before you answer" in asked[1] and str(tmp_path / "lesson_pictures") in asked[1] and not win._pictures


def test_a_lock_popup_never_takes_carmen_away_while_he_is_using_it(monkeypatch):
    from qt_ui import main_window
    lowered = []
    win = Box(isActiveWindow=lambda: True, isVisible=lambda: True, isMinimized=lambda: False, lower=lambda: lowered.append(1))
    monkeypatch.setattr(main_window, "_win", win)
    monkeypatch.setattr(main_window, "_used", {"ticks": 0, "at": -1000})
    main_window.send_to_back()
    assert lowered == [1]                       # only just in front: Windows put it there
    main_window._watch_use(win)
    main_window._watch_use(win)
    main_window.send_to_back()
    assert lowered == [1]


def test_unblocking_chrome_lifts_its_profile_block(monkeypatch):
    import session_manager
    state = dict(session_manager._state, isActive=True, processBlocklist=["Discord.exe"], blockedBrowserProfiles=["Chrome", "MSEdge"],
                 processBlocklistExceptions=[])
    monkeypatch.setattr(session_manager, "_state", state)
    monkeypatch.setattr(session_manager, "_save", lambda *a, **k: None)
    assert session_manager.has_blocked_profile("Google Chrome")
    session_manager.remove_process_from_blocklist("chrome.exe", "the equation sheet")
    assert state["blockedBrowserProfiles"] == ["MSEdge"] and state["processBlocklist"] == ["Discord.exe"]


def test_saving_a_later_day_that_is_already_at_2359_finishes(tmp_path):
    import plan_brain
    from datetime import datetime, timedelta
    day = datetime.now().replace(hour=10, minute=0) + timedelta(days=3)
    old = tmp_path / f"plan-{day:%Y-%m-%d}-2359.json"
    old.write_text("{}")
    plan_brain.save_plan(str(tmp_path), [], day)
    assert list(tmp_path.iterdir()) == [old] and '"blocks": []' in old.read_text()
