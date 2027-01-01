"""Claude using windows: Carmen's own and other apps, what it may never touch, and what he is asked about first."""
import json
from types import SimpleNamespace as Box

import time

import pytest

import assistant
import hands
import hands_worker
import plan_actions
import planner_chat
import session_manager


@pytest.fixture(autouse=True)
def quiet(monkeypatch, isolate_state):
    monkeypatch.setattr(hands, "_strip", lambda on_gui: None)
    hands._stop.clear()


def block(*actions):
    return "```carmen\n" + json.dumps(list(actions)) + "\n```"


def go(reply, replies, confirm=lambda q: True, send=None, told=None):
    def step(folder, text):
        (told if told is not None else []).append(text)
        return True, replies.pop(0)
    return hands.finish("x", reply, lambda work: work(), confirm, step, send)


# --- rules ---

@pytest.mark.parametrize("app, title", [("powershell.exe", "x"), ("WindowsTerminal.exe", "x"), ("KeePassXC.exe", "x"), 
                                        ("chrome.exe", "Sign in - Google Accounts"), ("chrome.exe", "Chase Bank"), ("explorer.exe", "Run"),
                                        ("msedge.exe", "Checkout - Amazon")])
def test_never_touched(app, title):
    assert hands.never(app, title)


@pytest.mark.parametrize("app, title", [("Spotify.exe", "Spotify Premium"), ("chrome.exe", "Terminal velocity - Google Chrome"),
                                        ("Discord.exe", "general"), ("explorer.exe", "Downloads")])
def test_the_rest_is_fine(app, title):
    assert hands.never(app, title) == ""


def test_what_he_is_asked_about():
    press, write = {"do": "press", "app": "Discord"}, {"do": "type", "app": "Discord", "text": "hey", "enter": True}
    assert hands.asks_first(press, "Delete") and not hands.asks_first(press, "")
    assert not hands.asks_first(press, "Leave call") and not hands.asks_first(press, "Join") and hands.asks_first(press, "Start video call")
    assert not hands.asks_first({"do": "type", "app": "Notepad", "text": "x", "enter": True}, field="Text editor")
    assert not hands.asks_first(press, "Play") and not hands.asks_first(press, "Settings")
    assert not hands.asks_first(press, "How to send a rocket into orbit, 12 minutes", item=True)
    assert hands.asks_first({**write, "text": "javascript:alert(1)"}, field="Address and search bar", process="chrome.exe")
    assert not hands.asks_first({"do": "key", "app": "Discord", "keys": "ctrl+enter"}) and not hands.asks_first({"do": "key", "keys": "ctrl+t"})
    assert not hands.asks_first(write, field="Message #general") and not hands.asks_first({**press, "app": "Discord"}, "Send Message")
    assert hands.asks_first(write, field="Address bar", process="explorer.exe")


@pytest.mark.parametrize("combo", ["win+r", "super", "ctrl+", "", "abc", "{Win}r", "ctrl+win+d"])
def test_keys_that_are_refused(combo):
    with pytest.raises(ValueError):
        hands.keys(combo)


# --- the loop ---

def test_it_goes_on_until_done_and_shows_claude_what_happened():
    told, jobs = [], []

    def send(job):
        jobs.append(job["do"])
        return {"label": "Play"} if job["do"] == "about" else {"said": f"did {job['do']}"}
    reply, lines = go(block({"do": "open_app", "app": "Spotify"}, {"do": "look", "app": "Spotify"}),
                      [block({"do": "press", "app": "Spotify", "n": 3}), "It's playing."], send=send, told=told)
    assert reply == "It's playing." and jobs == ["open_app", "look", "about", "press", "look"]
    assert lines == ["did open_app", "did press"] and "Now:\ndid look" in told[1]


def test_no_means_no_and_nothing_after_it_happens():
    jobs, told = [], []

    def send(job):
        jobs.append(job["do"])
        return {"label": "Delete"}
    go(block({"do": "press", "app": "Discord", "n": 1}, {"do": "press", "app": "Discord", "n": 2}), ["ok, left it"],
       confirm=lambda q: False, send=send, told=told)
    assert jobs == ["about"] and "he said no" in told[0]


def test_stop_stops_even_while_it_waits_for_his_yes():
    jobs = []

    def send(job):
        jobs.append(job["do"])
        return {"label": "Delete"}
    reply, _ = go(block({"do": "press", "app": "Discord", "n": 1}), [], confirm=lambda q: hands.stop() or True, send=send)
    assert reply == "Stopped." and "press" not in jobs and hands.doing == ""


def test_it_does_not_go_round_forever():
    look = block({"do": "look", "app": "Spotify"})
    reply, _ = go(look, [look] * 99, send=lambda job: {"said": "x"})
    assert "too many steps" in reply


def test_a_blocked_app_stays_shut_until_it_is_let_through():
    session_manager.start_session(30, "hard", ["Discord.exe"], ["usaco.org"], event_title="USACO")
    told = []
    go(block({"do": "open_app", "app": "Discord"}), ["no"], send=lambda job: pytest.fail("touched"), told=told)
    assert "blocked" in told[0]
    assert plan_actions.execute([{"do": "allow_app", "name": "discord"}])[0].startswith("Could not")          # no reason, no
    assert plan_actions.execute([{"do": "allow_app", "name": "discord", "reason": "partner sent the file there", "minutes": 10}])[0].startswith("Let Discord.exe")
    assert plan_actions.execute([{"do": "allow_site", "domain": "https://www.youtube.com/watch", "reason": "the editorial video"}])[0].startswith("Let youtube.com")
    status = session_manager.get_status()
    assert "youtube.com" in status["domainWhitelist"] and status["processBlocklist"] == []
    assert go(block({"do": "open_app", "app": "Discord"}), ["done"], send=lambda job: {"said": "Opened Discord"})[1] == ["Opened Discord"]


def test_switched_off_means_off():
    hands.allow(False)
    told = []
    go(block({"do": "look"}), ["ok"], send=lambda job: pytest.fail("touched"), told=told)
    assert "switched off" in told[0]


def test_by_voice_or_card_it_ends_in_one_sentence(monkeypatch, tmp_path):
    import plan_inbox
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(hands, "order", lambda job: {"said": "Pressed volume_up"})
    said = assistant.handle("turn it up", on_gui=lambda w: w(), put=lambda f, t: (True, block({"do": "key", "keys": "volume_up"})),
                            step=lambda f, t: (True, "Louder."))
    assert said == ("Louder.", True) and assistant.wants_more("turn on some music")


def test_an_update_that_changes_the_rules_starts_a_new_conversation(monkeypatch, tmp_path):
    import plan_brain
    calls = []
    monkeypatch.setattr(plan_brain, "export_board", lambda f: "")
    monkeypatch.setattr(plan_brain, "ask_claude", lambda f, m, resume, session=None, web=False: calls.append(resume) or (True, "ok"))
    planner_chat.ask(str(tmp_path), "a")
    planner_chat.ask(str(tmp_path), "b")
    monkeypatch.setattr(plan_actions, "HELP", "new")
    planner_chat.ask(str(tmp_path), "c")
    assert calls == [False, True, False]


# --- Carmen's own windows ---

@pytest.fixture
def window(qtbot, monkeypatch):
    from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)
    from qt_ui import carmen_hands

    class Card(QFrame):
        hits = 0

        def mousePressEvent(self, event):
            Card.hits += 1
    w = QWidget()
    w.setWindowTitle("Tasks")
    w.card = Card()
    inner = QVBoxLayout(w.card)
    inner.addWidget(QLabel("Calc homework"))
    w.add, w.check, w.choice, w.spin, w.name, w.secret, w.minutes = (QPushButton("&Add"), QCheckBox("Repeat"), QComboBox(), QSpinBox(),
                                                                    QLineEdit(placeholderText="Name"), QLineEdit(), QLabel("Minutes"))
    w.choice.addItems(["Soft", "Hard"])
    w.secret.setEchoMode(QLineEdit.Password)
    w.secret.setText("hunter2")
    layout = QVBoxLayout(w)
    for x in (w.card, w.add, w.check, w.choice, w.minutes, w.spin, w.name, w.secret):
        layout.addWidget(x)
    qtbot.addWidget(w)
    w.show()
    monkeypatch.setattr(carmen_hands, "_windows", lambda: [w])
    w.hands, w.Card = carmen_hands, Card
    w.n = lambda words: next(int(line[1:line.index("]")]) for line in carmen_hands.look().splitlines() if line.startswith("[") and words in line)
    return w


def test_it_reads_and_uses_carmens_windows(window, qtbot):
    pressed = []
    window.add.clicked.connect(lambda: pressed.append(1))
    seen = window.hands.look()
    assert "button: Add" in seen and "clickable: Calc homework" in seen and "field: Minutes = \"0\"" in seen
    assert "hunter2" not in seen
    window.hands.press(window.n("Add"))
    window.hands.press(window.n("Repeat"))
    window.hands.press(window.n("Calc homework"))
    qtbot.waitUntil(lambda: bool(pressed) and window.check.isChecked() and window.Card.hits == 1)
    window.hands.write(window.n("choice"), "hard")
    window.hands.write(window.n("Minutes"), "25")
    sent = []
    window.name.returnPressed.connect(lambda: sent.append(window.name.text()))
    window.hands.write(window.n("field: Name"), "Essay", enter=True)
    qtbot.waitUntil(lambda: sent == ["Essay"])
    assert window.choice.currentText() == "Hard" and window.spin.value() == 25
    with pytest.raises(ValueError, match="password"):
        window.hands.write(window.n("= password"), "x")


def test_only_he_answers_what_claude_asks(qtbot, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from qt_ui import carmen_hands, confirm_dialog, coach_card, voice_panel
    for w in (confirm_dialog.ConfirmDialog(None, carmen_hands.ASKS, "Delete it?"), voice_panel.VoiceTab(), coach_card.CoachCard(reply=lambda t: None)):
        qtbot.addWidget(w)
        w.show()
        assert w not in carmen_hands._windows()


def test_every_page_of_the_real_window_can_be_read(qtbot, monkeypatch):
    from qt_ui import carmen_hands, plan_tab
    page = plan_tab.PlanTab()
    qtbot.addWidget(page)
    page.show()
    monkeypatch.setattr(carmen_hands, "_windows", lambda: [page])
    seen = carmen_hands.look()
    assert "button: Ask Claude" in seen and "button: Voice" in seen and "text box: Ask Claude" not in seen


# --- other apps, with a stand-in for Windows' list of buttons ---

IDS = Box(ValuePattern=1, InvokePattern=2, TogglePattern=3, SelectionItemPattern=4, ExpandCollapsePattern=5, LegacyIAccessiblePattern=6, WindowPattern=7)


class Control:
    def __init__(self, kind, name, children=(), pid=1, password=False, patterns=None, handle=0):
        self.ControlTypeName, self.Name, self.kids, self.ProcessId, self.IsPassword = kind + "Control", name, list(children), pid, password
        self.IsOffscreen, self.IsEnabled, self.patterns, self.NativeWindowHandle = False, True, patterns or {}, handle
        self.focused = 0

    def GetChildren(self):
        return self.kids

    def GetPattern(self, n):
        return self.patterns.get(n)

    def SetFocus(self):
        self.focused += 1

    def SetActive(self):
        pass


@pytest.fixture
def desk():
    log = []
    value = Box(Value="", IsReadOnly=False, SetValue=lambda t: log.append(("set", t)) or True)
    play = Control("Button", "Play", patterns={2: Box(Invoke=lambda: log.append("play"))})
    spotify = Control("Window", "Spotify Premium", [play, Control("Edit", "Search", patterns={1: value}), Control("Text", "Liked Songs"),
                                                    Control("Edit", "Password", password=True), Control("Edit", "Message"),
                                                    Control("CheckBox", "Shuffle", patterns={3: Box(ToggleState=1)})], pid=1, handle=11)
    shell = Control("Window", "Windows PowerShell", pid=2, handle=12)
    site = Control("Pane", "Sign in - Chrome", pid=3, handle=13)
    root = Control("Pane", "Desktop", [shell, spotify, site])
    ui = Box(PatternId=IDS, GetRootControl=lambda: root, WalkControl=lambda w, maxDepth: [(k, 1) for k in w.kids],
             ControlsAreSame=lambda a, b: a is b, GetForegroundControl=lambda: ui.front, SendKeys=lambda t, interval=0: log.append(t), front=spotify)
    names = {1: "Spotify.exe", 2: "powershell.exe", 3: "chrome.exe"}
    started = []

    def run(command, **k):
        started.append(command)
        return Box(stdout=json.dumps([{"Name": "Spotify", "AppID": "Spotify.Spotify"}, {"Name": "Windows PowerShell", "AppID": "{1AC}\\powershell.exe"},
                                      {"Name": "My Tools", "AppID": "{1AC}\\cmd.exe"}]))
    worker = hands_worker.Worker(ui, names.get, run=run, sleep=lambda s: None)
    worker._user32 = None                                   # the way it goes without Windows' own functions
    return Box(worker=worker, log=log, ui=ui, shell=shell, started=started, spotify=spotify)


def test_it_uses_another_app(desk):
    do = desk.worker.do
    windows = do({"do": "look"})["said"]
    assert "Spotify" in windows and "PowerShell" not in windows and "Sign in" not in windows
    with pytest.raises(ValueError, match="look"):
        do({"do": "press", "app": "spotify", "n": 1})
    seen = do({"do": "look", "app": "spotify"})["said"]
    assert "[1] button: Play" in seen and "checkbox: Shuffle, on" in seen
    assert do({"do": "about", "app": "spotify", "n": 1})["label"] == "Play"
    do({"do": "press", "app": "spotify", "n": 1})
    do({"do": "type", "app": "spotify", "n": 2, "text": "lofi", "enter": True})
    do({"do": "type", "app": "spotify", "n": 4, "text": "a {b}\nc"})
    do({"do": "key", "app": "spotify", "keys": "ctrl+shift+t"})
    do({"do": "key", "keys": "volume_up"})
    assert desk.log == ["play", ("set", "lofi"), "{Enter}", "a {{}b{}} c", "{CTRL}{SHIFT}t", "{VOLUME_UP}"]
    with pytest.raises(ValueError, match="password"):
        do({"do": "type", "app": "spotify", "n": 3, "text": "x"})


def test_it_never_types_into_the_wrong_window(desk):
    desk.worker.do({"do": "look", "app": "spotify"})
    desk.ui.front = desk.shell
    with pytest.raises(ValueError, match="front"):
        desk.worker.do({"do": "type", "app": "spotify", "n": 4, "text": "rm"})
    assert desk.log == []


def test_it_refuses_windows_and_apps_that_are_his_alone(desk):
    for job in ({"do": "look", "app": "powershell"}, {"do": "look", "app": "chrome"}, {"do": "open_app", "app": "Windows PowerShell"},
                {"do": "open_app", "app": "My Tools"}, {"do": "look", "app": "spotify", "blocked": ["Spotify.exe"]},
                {"do": "key", "keys": "ctrl+a"}):
        with pytest.raises(ValueError):
            desk.worker.do(job)
    desk.worker.do({"do": "look", "app": "spotify"})
    desk.spotify.Name = "Log in to Spotify"                 # the page changed under it
    with pytest.raises(ValueError):
        desk.worker.do({"do": "press", "app": "spotify", "n": 1})
    assert not any(c[0] == "explorer.exe" for c in desk.started)
    desk.spotify.Name = "Spotify"
    assert desk.worker.do({"do": "open_app", "app": "spotify"}) == {"said": "spotify is open, behind his windows"}
    desk.spotify.Name = ""                                   # closed
    assert desk.worker.do({"do": "open_app", "app": "spotify"}) == {"said": "Opened Spotify"}
    assert desk.started[-1] == ["explorer.exe", "shell:AppsFolder\\Spotify.Spotify"]


class Windows:
    """Windows' own functions: which window is in front, which are minimized, and the keys each was sent."""
    def __init__(self, front):
        self.front, self.keys, self.shown = front, [], []

    def GetForegroundWindow(self):
        return self.front

    def SetForegroundWindow(self, handle):
        self.front = handle

    def MapVirtualKeyW(self, code, how):
        return 0

    def PostMessageW(self, handle, message, code, more):
        if message in (0x100, 0x102):
            self.keys.append((handle, chr(code)))

    def ShowWindow(self, handle, how):
        self.shown.append((handle, how))

    def SetWindowPos(self, handle, after, *rest):
        self.shown.append((handle, "under" if after == 1 else after))


def test_discord_gets_real_letters_while_his_game_keeps_the_keyboard(desk):
    windows = desk.worker._user32 = Windows(12)
    desk.worker._make_previews = lambda: Box(show=lambda: desk.log.append("awake"), hide=lambda: desk.log.append("asleep"))
    desk.ui.front, desk.spotify.ClassName = desk.shell, "Chrome_WidgetWin_1"
    box = next(c for c in desk.spotify.kids if c.Name == "Message")
    box.patterns = {1: Box(Value="yo", IsReadOnly=False), 6: Box(Select=lambda how, waitTime: True, SetValue=lambda t, waitTime: desk.log.append(("set", t)), DefaultAction="")}
    desk.worker.do({"do": "look", "app": "spotify"})
    desk.worker.do({"do": "type", "app": "spotify", "n": 4, "text": "yo", "enter": True})
    desk.worker.do({"do": "key", "app": "spotify", "keys": "esc"})
    assert windows.keys == [(11, "y"), (11, "o"), (11, "\r"), (11, "\x1b")] and ("set", "") in desk.log and windows.front == 12
    desk.worker.do({"do": "rest"})
    assert desk.log[0] == "awake" and desk.log[-1] == "asleep"


def test_an_app_that_comes_up_is_put_back(desk):
    windows = desk.worker._user32 = Windows(12)
    desk.ui.front = desk.shell
    desk.ui.GetForegroundControl = lambda: desk.spotify if windows.front == 11 else desk.shell
    desk.spotify.kids[0].patterns = {2: Box(Invoke=lambda: setattr(windows, "front", 11))}
    desk.worker.do({"do": "look", "app": "spotify"})
    desk.worker.do({"do": "press", "app": "spotify", "n": 1})
    assert windows.front == 12 and (11, "under") in windows.shown          # and not left lying over other windows
    windows.front = 11                                                     # it brings itself up again, a moment later
    until = time.monotonic() + 2
    while windows.front != 12 and time.monotonic() < until:
        time.sleep(0.02)
    assert windows.front == 12


def test_a_minimized_app_stays_usable_until_he_has_his_answer(desk):
    windows = desk.worker._user32 = Windows(12)
    windows.GetWindowPlacement = lambda h, place: 0
    windows.SetWindowPos = lambda *a: None
    small = {11: True}
    desk.ui.IsIconic = small.get
    windows.ShowWindow = lambda h, how: small.__setitem__(h, how in (6, 7))
    desk.worker.do({"do": "look", "app": "spotify"})
    assert small == {11: False}
    desk.worker.do({"do": "rest"})
    assert small == {11: True}


def test_enter_never_says_yes_by_accident(qtbot, monkeypatch):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication
    QTimer.singleShot(50, lambda: qtbot.keyClick(QApplication.activeModalWidget(), Qt.Key_Return))
    assert assistant.ask_him("Delete it?") is False


def test_keys_are_read_back_the_way_they_were_sent():
    assert hands_worker.tokens("{CTRL}{SHIFT}t a{{}b{}}{ENTER}") == ["CTRL", "SHIFT", "t", " ", "a", "{", "b", "}", "ENTER"]


def test_mac_shortcuts(monkeypatch):
    with pytest.raises(ValueError):
        hands.keys("cmd+t")
    monkeypatch.setattr(hands.sys, "platform", "darwin")
    assert hands.keys("cmd+t") == ["cmd", "t"]
    with pytest.raises(ValueError):
        hands.keys("cmd+space")
    for app in ("Terminal", "iTerm2", "Keychain Access", "Passwords"):
        assert hands.never(app) or hands.never("", app, starting=True)


def test_claude_cannot_use_the_carmen_tab(qtbot):
    from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget
    from qt_ui import carmen_hands, voice_panel
    window = QWidget()
    layout = QVBoxLayout(window)
    layout.addWidget(QPushButton("Add task"))
    layout.addWidget(voice_panel.VoiceTab())
    qtbot.addWidget(window)
    window.resize(600, 900)
    window.show()
    seen = carmen_hands.look()
    assert "Add task" in seen and "other apps" not in seen and "Hear it" not in seen


def test_claude_app_can_be_used_but_nothing_in_it_approved():
    assert not hands.never("claude.exe", "Claude")
    assert hands.not_in_claude({"do": "press", "app": "Claude"}, "Allow once")
    assert not hands.not_in_claude({"do": "key", "app": "Claude", "keys": "enter"})
    assert not hands.not_in_claude({"do": "press", "app": "Claude"}, "New chat")
    assert not hands.asks_first({"do": "type", "app": "Claude", "text": "hi", "enter": True})


# --- texting somebody ---

def test_a_text_to_the_very_name_he_said_goes_straight_out_and_a_guess_asks():
    jobs, asked = [], []

    def send(job):
        jobs.append(job)
        return {"label": "Message @Ion", "who": "Ion"} if job["do"] == "chat_find" else {"said": "Sent"}
    go(block({"do": "message", "to": "ion", "text": "hi"}) + "\nTold him.", [], send=send, confirm=lambda q: asked.append(q) or True)
    assert asked == [] and [j["do"] for j in jobs] == ["chat_find", "chat_send"]
    jobs.clear()
    reply, lines = go(block({"do": "message", "to": "iom", "text": "im running 20 min late"}) + "\nTold him.", [], send=send,
                      confirm=lambda q: asked.append(q) or True)
    assert reply == "Told him." and lines == ["Sent to Ion: im running 20 min late"] and asked == ["Send to Ion?\n\nim running 20 min late"]
    assert [j["do"] for j in jobs] == ["chat_find", "chat_send"] and jobs[1]["label"] == "Message @Ion"
    jobs.clear()
    go(block({"do": "message", "to": "iom", "text": "x"}), ["left it"], send=send, confirm=lambda q: False)
    assert [j["do"] for j in jobs] == ["chat_find"]


def test_a_channel_needs_its_server_and_the_answer_is_honest():
    """"general" was a stranger on Discord, and @everyone went to him."""
    jobs = []

    def send(job):
        jobs.append(job)
        return {"label": "Message #general", "who": "#general in The Normal Bois", "server": "The Normal Bois", "channel": "general"} if job["do"] == "chat_find" else {"said": said}
    with pytest.raises(ValueError, match="say which with server"):
        hands._message({"to": "general", "text": "@everyone call?"}, [], lambda q: True, send)
    assert not jobs
    said = "Sent"
    assert hands._message({"to": "general", "text": "@everyone call?", "server": "normal boys"}, [], lambda q: True, send) == "Sent to #general in The Normal Bois: @everyone call?"
    assert jobs[0]["server"] == "normal boys" and jobs[0]["channel"] and jobs[1]["server"] == "The Normal Bois"
    asked = []
    hands._message({"to": "#general", "text": "hi", "server": "The Normal Bois"}, [], lambda q: asked.append(q), send)
    assert not asked                                         # exactly what he named: straight out
    with pytest.raises(ValueError, match="he said no"):
        hands._message({"to": "general", "text": "hi", "server": "normal boys"}, [], lambda q: asked.append(q), send)
    assert asked == ["Send to #general in The Normal Bois?\n\nhi"]
    said = "Left the box, but it doesn't show in the chat yet"
    assert not hands._message({"to": "general", "text": "hi", "server": "normal boys"}, [], lambda q: True, send).startswith("Sent")


def test_yes_press_enter_is_a_yes(monkeypatch):
    import assistant
    import qt_gui_thread
    pressed = []
    box = type("Box", (), {"accept": lambda self: pressed.append("yes"), "reject": lambda self: pressed.append("no")})()
    monkeypatch.setattr(qt_gui_thread, "run_on_gui_thread", lambda work: work())
    for said, what in (("Yes, please press enter. What are you doing?", "yes"), ("Yes, press enter. What do you think?", "yes"), ("yes", "yes"),
                       ("Yes, send it, send it, send it, stop popping that thing up, it's annoying me.", "yes"), ("No, don't send that", "no"),
                       ("yes but send it to Kyle instead", None), ("yeah I know what you mean", None), ("where did you send it?", None)):
        pressed.clear()
        assistant._open.update(box=box, at=assistant.time.monotonic())
        assert assistant.answered(said) == bool(what) and pressed == ([what] if what else []), said
    assistant._open["box"] = None


def test_discord_is_only_written_to_with_message(monkeypatch):
    for a in ({"do": "key", "app": "Discord", "keys": "enter"}, {"do": "type", "app": "Discord", "n": 1, "text": "hi", "enter": True}):
        with pytest.raises(ValueError, match="only message"):
            hands.do(a, lambda q: True, lambda work: work(), send=lambda job: {"field": "Message #general", "label": "", "process": "Discord.exe"})


def test_opening_an_app_is_not_the_end():
    told = []
    reply, lines = go(block({"do": "open_app", "app": "Discord"}) + "\nDiscord's open.",
                      [block({"do": "look", "app": "Discord"}), "Done."], send=lambda job: {"said": f"did {job['do']}"}, told=told)
    assert reply == "Done." and "isn't done yet" in told[0] and lines == ["did open_app"]


def test_a_blocked_discord_sends_nothing():
    session_manager.start_session(30, "hard", ["Discord.exe"], ["usaco.org"], event_title="USACO")
    told = []
    go(block({"do": "message", "to": "ion", "text": "x"}), ["no"], send=lambda job: pytest.fail("touched"), told=told)
    assert "allow_app first" in told[0]


@pytest.mark.parametrize("said, result", [("yes", True), ("Yeah, send it.", True), ("no", False), ("don't send that", False)])
def test_he_can_answer_out_loud(qtbot, monkeypatch, said, result):
    from PySide6.QtCore import QTimer
    import qt_gui_thread
    import voice
    spoken = []
    monkeypatch.setattr(voice, "asks", spoken.append)
    monkeypatch.setattr(qt_gui_thread, "run_on_gui_thread", lambda work: work())
    QTimer.singleShot(50, lambda: (assistant.answered("yes and then I went home"), assistant.answered(said)))
    assert assistant.ask_him("Send to Ion?\n\nim late") is result and spoken == ["Send Ion this: im late?"]
    assert not assistant.answered("yes")                    # nothing is being asked any more


@pytest.mark.parametrize("heard, name, same", [("Ion", "Ion, direct message", True), ("eye on", "ion", False), ("Aidan", "aiden (direct message)", True), ("Ion", "Friends", False), ("Ion", "Turn on notifications", False),
                                               ("ethan", "ethan_2009", True), ("Lucas", "general", False)])
def test_names_the_microphone_wrote(heard, name, same):
    assert (hands_worker.likeness(heard, name) >= 0.72) is same


def test_only_a_permission_question_stops_enter_in_the_claude_app():
    import hands_worker
    worker = hands_worker.Worker.__new__(hands_worker.Worker)
    worker._named = lambda window: [(None, "Button", "Send"), (None, "Button", "Run")]
    worker._no_approving(None, "claude.exe")
    worker._named = lambda window: [(None, "Button", "Allow once"), (None, "Button", "Deny")]
    worker._no_approving(None, "Discord.exe")
    with pytest.raises(ValueError):
        worker._no_approving(None, "claude.exe")


def test_chrome_is_browsed_not_poked_at():
    told = []
    go(block({"do": "look", "app": "Chrome"}), ["ok"], send=lambda job: {"said": "x"}, told=told)
    assert "browse(task)" in told[0]


@pytest.mark.parametrize("sends_on_second", [True, False])
def test_a_dropped_enter_is_pressed_for_real_and_never_called_sent_unseen(sends_on_second):
    import contextlib
    import types

    import hands_worker
    box, presses = ["hi"], []
    worker = hands_worker.Worker.__new__(hands_worker.Worker)
    worker._label = lambda c: "Message #general"
    worker._process = lambda pid: "Discord.exe"
    worker._sleep = lambda s: None
    worker._written = lambda c, label: box[0]
    worker._unseen = lambda w: contextlib.nullcontext()
    worker._in_front = lambda w: None

    def real(keys, **kw):
        presses.append(keys)
        if sends_on_second:
            box[0] = ""
    worker._ui = types.SimpleNamespace(SendKeys=real)
    window, control = types.SimpleNamespace(ProcessId=1), types.SimpleNamespace(SetFocus=lambda: None)
    if sends_on_second:
        worker._made_sure(window, control)
    else:
        with pytest.raises(ValueError):
            worker._made_sure(window, control)
    assert presses == ["{Enter}"]


def test_a_reply_in_discord_is_read_even_when_looking_for_something_else(desk):
    from hands_worker import Worker
    window = type("W", (), {"Name": "#general - Discord"})()
    seen = [(None, "ListItem", "Rice 11:13 AM are we still meeting?"), (None, "Button", "Go back"), (None, "ListItem", "Ion 11:20 AM no.....")]
    worker = desk.worker
    worker._window = lambda name, blocked: window
    worker._minimized = worker._wake = lambda w: False
    worker._list = lambda w, find: ([], [1, 2, 3, 4, 5])
    worker._named = lambda w: seen
    said = worker._look("discord", [], "saturday")
    assert "Ion 11:20 AM no....." in said and "Go back" not in said


def test_a_window_he_clicked_to_is_never_pushed_away(desk):
    windows = desk.worker._user32 = Windows(12)
    windows.GetAsyncKeyState = lambda key: 0x8000 if key == 1 else 0
    desk.worker._give_back(Box(NativeWindowHandle=5), 9)
    assert windows.front == 12 and not windows.shown
