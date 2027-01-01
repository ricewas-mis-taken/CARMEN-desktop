"""Talking to Claude: what counts as being talked to, what is done with it, and that off is off."""
import hashlib
import io
import json
import tarfile
from datetime import datetime, timedelta

import pytest

import assistant
import coach
import plan_actions
import plan_inbox
import session_manager
import voice
import voice_worker
import wake


@pytest.mark.parametrize("said, meant", [
    ("Claude, move my research 20 minutes back.", "move my research 20 minutes back"),
    ("Hey, Claude, what do I have right now?", "what do I have right now?"), ("Claude.", ""), ("Hey Claude", ""),
    ("Cloud search for binary search on YouTube", "search for binary search on YouTube"), ("Clawed, remember that Ben hates nuts", "remember that Ben hates nuts")])
def test_what_is_for_claude(said, meant):
    assert wake.meant(said) == meant


@pytest.mark.parametrize("said", ["The cloud is really dark today.", "He clawed his way back.", "I told Claude about it yesterday.", "Cloud storage is full",
                                  "God, what a day", "", "So the clause in the contract", "Can you pass me the remote?", "Quote what he said"])
def test_what_is_not_for_claude(said):
    assert wake.meant(said) is None


def ears(*texts):
    now, told, asked, texts = [0], [], [], list(texts)

    def write(samples):
        asked.append(len(samples))
        return texts.pop(0)
    return voice_worker.Ears(write, lambda **w: told.append(w), lambda: now[0]), told, asked, now


def test_what_isnt_for_claude_is_only_written_down_far_enough_to_know_that():
    e, told, asked, _ = ears("so then he told me")
    e.hear([0] * 16000 * 20)
    assert told == [] and asked == [int(2.5 * 16000)]


def test_the_name_alone_opens_a_short_window():
    e, told, _, now = ears("Claude.", "move it back an hour.", "and another thing")
    e.hear([0] * 8000)
    now[0] = 5
    e.hear([0] * 32000)
    e.hear([0] * 32000)                       # used up: the next sentence needs the name again
    assert told == [{"woke": True}, {"heard": "move it back an hour."}]


def test_it_can_be_interrupted_and_does_not_answer_itself():
    e, told, _, _ = ears("Yeah, what do you want?", "Claude, stop.")
    e.expect()
    e.speaking = True
    e.hear([0] * 16000)
    e.hear([0] * 16000)
    assert told == [{"stop": True, "said": "stop"}]


def test_text_is_read_the_way_people_say_it():
    assert voice_worker.speakable("**Physics** at 16:05, 20 min. See https://x.com/a") == "Physics at 4 oh 5, 20 minutes. See the link"
    assert voice_worker.sentences("Moved to 15:00. Go!") == ["Moved to 3 o'clock.", "Go!"]


class Pipe:
    def __init__(self):
        self.lines = []

    def write(self, line):
        self.lines.append(json.loads(line))

    def flush(self):
        pass


class Worker:
    def __init__(self):
        self.stdin = Pipe()

    def poll(self):
        return None


@pytest.fixture
def worker(monkeypatch, tmp_path):
    w = Worker()
    monkeypatch.setattr(voice, "_worker", w)
    monkeypatch.setattr(voice, "_state", {"note": "", "busy": False, "listening": False, "speaking": 0, "asked": False, "teach": "", "level": 0.0, "level_at": 0.0, "working": 0, "hushed": False})
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(coach, "_listeners", [voice.speaks])
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    return w


def test_off_until_switched_on(worker):
    assert voice.settings() == {"speak": False, "listen": False, "guess": False, "ptt": False, "speed": voice.SPEED, "voice": voice.VOICE}
    coach.say("claude", "Back to it.")
    assert worker.stdin.lines == []


def test_the_coach_speaks_when_that_is_on(worker, monkeypatch):
    monkeypatch.setattr(voice, "settings", lambda: {"speak": True, "listen": False})
    coach.say("claude", "Back to it.")
    coach.say("me", "ok")
    assert worker.stdin.lines == [{"say": "Back to it."}] and voice.speaking()


def test_a_spoken_question_goes_through_the_coach_and_is_answered_out_loud(worker, qtbot):
    voice._event({"heard": "move calc back"})
    qtbot.waitUntil(lambda: any("couldn't reach Claude" in line.get("say", "") for line in worker.stdin.lines))
    assert "On it." not in str(worker.stdin.lines) and coach.thread()[0]["text"] == "move calc back"


def test_a_download_that_is_not_the_right_one_is_thrown_away(tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "FOLDER", str(tmp_path))
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:bz2") as t:
        info = tarfile.TarInfo("model/a.onnx")
        info.size = 3
        t.addfile(info, io.BytesIO(b"abc"))
    data = packed.getvalue()
    with pytest.raises(RuntimeError):
        voice._fetch("https://x/model.tar.bz2", "0" * 64, "model", 0, 10, lambda *a, **k: io.BytesIO(data))
    assert not list(tmp_path.iterdir())
    voice._fetch("https://x/model.tar.bz2", hashlib.sha256(data).hexdigest(), "model", 0, 10, lambda *a, **k: io.BytesIO(data))
    assert [p.name for p in tmp_path.iterdir()] == ["model"] and (tmp_path / "model" / "a.onnx").read_bytes() == b"abc"


# --- doing things ---

NOW = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)


@pytest.fixture
def day(tmp_path, monkeypatch, isolate_state):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(NOW.year, NOW.month, NOW.day, 12, 0)
    for module in (coach, plan_actions):
        monkeypatch.setattr(module, "datetime", Clock)
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(coach, "_listeners", [])
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    (tmp_path / f"plan-{NOW:%Y-%m-%d}-0001.json").write_text(json.dumps({"blocks": [
        {"id": "r", "title": "TypeSense: research", "start": "15:00", "end": "15:30"},
        {"id": "c", "title": "Calc", "start": "15:40", "end": "16:00"}, {"id": "f", "title": "Food: lunch", "start": "12:00", "end": "12:45"}]}))
    return lambda: {b["title"]: f"{b['start']:%H:%M}" for b in plan_inbox.load_blocks(str(tmp_path), NOW)}


def test_move_my_research_20_minutes_back(day):
    assert plan_actions.execute([{"do": "move_block", "title": "research", "later_by": 20}]) == ["Moved TypeSense: research to 15:20"]
    assert day()["TypeSense: research"] == "15:20" and day()["Calc"] == "16:00"
    assert plan_actions.execute([{"do": "remove_block", "title": "calc"}]) == ["Took Calc out of today"] and "Calc" not in day()
    assert plan_actions.execute([{"do": "move_block", "title": "nope", "later_by": 5}])[0].startswith("Could not")


def test_what_went_wrong_on_new_years_eve(day, tmp_path):
    """Every one of these was answered with "Could not" that evening."""
    from datetime import timedelta
    sunday = NOW + timedelta(days=3)
    name = f"{sunday:%Y-%m-%d}"
    (tmp_path / f"plan-{name}-0001.json").write_text(json.dumps({"blocks": [
        {"id": "h", "title": "Chinese: homework", "start": "10:00", "end": "10:30"}, {"id": "b", "title": "Break", "start": "10:30", "end": "10:40"},
        {"id": "r", "title": "Romeo and Juliet: lines", "start": "20:50", "end": "21:20"}, {"id": "f", "title": "Free time", "start": "21:30", "end": "23:30"}]}))
    then = lambda: {b["title"]: f"{b['start']:%H:%M}-{b['end']:%H:%M}" for b in plan_inbox.load_blocks(str(tmp_path), sunday)}
    do = lambda **a: plan_actions.execute([{"day": name, **a}])[0]
    assert do(do="add_block", title="Smart bulbs", minutes=15) == f"Added Smart bulbs on {sunday:%A} at 10:40"
    assert do(do="remove_block", title="romeo") == f"Took Romeo and Juliet: lines out of {sunday:%A}" and not any("Romeo" in t for t in then())
    assert do(do="add_block", title="Hoofball: second half", minutes=25, start="20:50").endswith("at 20:50")
    assert do(do="move_block", title="chinese", start="09:00").endswith("to 09:00")
    assert do(do="resize_block", title="chinese", minutes=60).endswith("60 minutes, until 10:00")
    assert then()["Chinese: homework"] == "09:00-10:00" and then()["Hoofball: second half"] == "20:50-21:15"
    assert "there is: Break" in do(do="remove_block", title="Physics") or "there is:" in do(do="remove_block", title="Physics")
    assert "has no plan yet" in plan_actions.execute([{"do": "add_block", "title": "X", "minutes": 5, "day": f"{NOW + timedelta(days=90):%Y-%m-%d}"}])[0]


def test_a_full_evening_gives_way(day, tmp_path):
    (tmp_path / f"plan-{NOW:%Y-%m-%d}-0002.json").write_text(json.dumps({"blocks": [
        {"id": "h", "title": "Hoofball", "start": "11:40", "end": "12:20"}, {"id": "a", "title": "ExploraVision", "start": "12:20", "end": "12:50"},
        {"id": "f", "title": "Free time", "start": "12:50", "end": "14:00"}]}))
    session_manager.start_session(20, "hard", [], [], event_title="Hoofball", source="plan")
    assert plan_actions.execute([{"do": "remove_block", "title": "hoofball"}])[0].endswith("end it first.") or "end it first" in plan_actions.execute([{"do": "remove_block", "title": "hoofball"}])[0]
    assert plan_actions.execute([{"do": "resize_block", "title": "hoofball", "minutes": 65}])[0].startswith("Hoofball is now 65 minutes")
    assert day()["Free time"] > "12:50" and day()["ExploraVision"] >= "12:45"
    session_manager.end_session(None, "early")
    assert plan_actions.execute([{"do": "remove_block", "title": "hoofball"}]) == ["Took Hoofball out of today"]


def test_youtube_opens_but_not_through_a_block(day, monkeypatch):
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    look = [{"do": "search_youtube", "query": "binary search & c++"}]
    assert plan_actions.execute(look) == ["Opened youtube.com"]
    assert opened == ["https://www.youtube.com/results?search_query=binary+search+%26+c%2B%2B"]
    session_manager.start_session(30, "hard", [], ["usaco.org"], event_title="USACO")
    assert "isn't allowed until USACO" in plan_actions.execute(look)[0] and len(opened) == 1
    assert plan_actions.execute([{"do": "open_url", "url": "https://usaco.org/x"}]) == ["Opened usaco.org"]
    for bad in ("file:///c:/x", "javascript:alert(1)", "calc.exe"):
        assert plan_actions.execute([{"do": "open_url", "url": bad}])[0].startswith("Could not")


def test_remember_goes_into_the_brain(day, tmp_path):
    plan_actions.execute([{"do": "remember", "text": "Ben is allergic\nto nuts"}])
    assert "Ben is allergic to nuts" in (tmp_path / "Remember.md").read_text(encoding="utf-8")


def test_what_really_happened_beats_what_was_announced(day):
    reply = 'Moved it!\n```carmen\n[{"do":"move_block","title":"nope","later_by":5}]\n```'
    said, over = assistant.handle("x", on_gui=lambda work: work(), put=lambda f, t: (True, reply))
    assert "Could not" in said and "Moved it" not in said and over
    assert assistant.handle("x", put=lambda f, t: (True, "Which one?")) == ("Which one?", False)
    assert assistant.handle("x", put=lambda f, t: (False, "limit")) is None


def test_the_coach_hands_over_what_it_cannot_do_and_moves_blocks_itself(day):
    handed = []

    def helper(text):
        handed.append(text)
        return "Here you go.", True

    class Idle:
        def get_status(self):
            return {"isActive": False}
    coach.reply("search binary search on youtube", Idle(), NOW, lambda *a, **k: pytest.fail("not the coach's"), helper)
    coach.reply("is it raining", Idle(), NOW, lambda *a, **k: {"hand_over": True, "say": "no idea"}, helper)
    assert len(handed) == 2 and coach.thread()[-1]["done"] and "no idea" not in str(coach.thread())
    coach.reply("push calc", Idle(), NOW, lambda *a, **k: {"say": "Calc is at 4:30.", "done": True,
                                                          "changes": [{"do": "move", "id": "c", "start": "16:30"}]}, helper)
    assert day()["Calc"] == "16:30" and len(handed) == 2


def test_nothing_new_lands_after_his_free_time(day, tmp_path):
    at = lambda h, m=0: NOW.replace(hour=h, minute=m)
    blocks = [{"id": "p", "title": "Packet", "todo": "", "start": at(20), "end": at(21, 30)},
              {"id": "z", "title": "Free time", "todo": "", "start": at(21, 50), "end": at(22, 50)}]
    add = lambda start, minutes: coach.change_plan(blocks, [{"do": "add", "title": "x", "start": start, "minutes": minutes}], NOW)
    assert add("21:50", 30) is None and add("23:00", 20) is None and add("18:00", 30)


# --- the card ---

def test_the_card_closes_itself_when_the_talk_is_over_but_not_while_he_types(qtbot, monkeypatch):
    from qt_ui import coach_card
    card = coach_card.CoachCard(reply=lambda text: None)
    qtbot.addWidget(card)
    monkeypatch.setattr(card, "underMouse", lambda: False)
    card.show()
    card.close_when_read("ok")
    assert card._leaving.isActive()
    card.entry.setText("wait")
    assert not card._leaving.isActive()
    card._leave()
    assert card.isVisible()
    card.entry.clear()
    card._leave()
    assert not card.isVisible()


def test_a_long_answer_makes_the_card_taller_not_the_text_run_off(qtbot):
    from qt_ui import coach_card
    card = coach_card.CoachCard(reply=lambda text: None)
    qtbot.addWidget(card)
    card.refresh()
    card.put_in_corner()
    card.show()
    height, bottom = card.height(), card.y() + card.height()
    card.entry.setText("this is a pretty long answer that used to run off to the left " * 4)
    qtbot.waitUntil(lambda: card.height() > height + 30)
    assert card.y() + card.height() == bottom


def test_only_a_talk_he_started_goes_on_without_the_name(worker, monkeypatch):
    e, told, _, now = ears("so anyway", "yes", "yeah whatever")
    now[0] = 1
    e.spoke(asked=False)                      # the coach asked something by itself: people around him keep talking
    now[0] = 4
    e.hear([0] * 16000)
    e.spoke(asked=True)
    now[0] = 7
    e.hear([0] * 16000)
    e.spoke(asked=False)
    e.hear([0] * 16000)
    assert told == [{"heard": "yes"}]
    monkeypatch.setitem(voice._state, "asked", True)
    coach.say("claude", "Which one?")
    assert worker.stdin.lines == [{"say": "Which one?", "expect": True}]


# --- who is talking, and what isn't the name ---

@pytest.mark.parametrize("said", ["Cup.", "Cool.", "Could be.", "Cloud.", "Club.", "God, what a day", "Quad.", "Crowd"])
def test_short_words_are_not_the_name(said):
    assert wake.meant(said) is None


def test_ways_he_says_it_that_it_learned():
    assert wake.meant("Clot.") is None and wake.meant("Clot.", {"clot"}) == "" and wake.meant("Claude. Claude, move it") == "move it"


def test_it_does_not_listen_to_itself():
    e, told, asked, now = ears("Claude has moved it to three.", "moved it to three", "yes do it")
    now[0] = 100
    e.says("Claude has moved it to three. Is that fine?")
    e.hear([0] * 32000)                       # its own words out of the speakers
    now[0] = 103
    e.spoke(asked=True)
    assert e.fresh
    now[0] = 103.5
    e.hear([0] * 16000)                       # the end of them, handed over after it stopped
    now[0] = 107
    e.hear([0] * 16000)
    assert told == [{"heard": "yes do it"}]


def test_somebody_else_is_ignored_but_anyone_can_make_it_stop():
    e, told, _, _ = ears("Claude, open Discord.", "Claude, stop.")
    e.like_him = lambda samples: False
    e.hear([0] * 32000)
    e.hear([0] * 16000)
    assert told == [{"stop": True, "said": "stop"}]


def test_teaching_it_his_voice(tmp_path):
    texts = ["Claude.", "what is this whole sentence about", "Clot.", "Claude", "Flawed.", "Clot", "Hey Claude.", "cup could crowd cloud club", "Claude move",
             "Claude move my research back", "Claude search for it", "I have to do physics tonight"]
    told = []
    path = tmp_path / "me.json"
    t = voice_worker.Teacher(lambda s: texts.pop(0), lambda s: [1.0, 0.0], str(path), tell=lambda **w: told.append(w))
    for seconds in (1, 2, 1, 1, 1, 1, 1, 3, 1, 3, 3, 5):
        t.hear([0] * (seconds * 16000))
    assert t.over and told[-1]["ok"] and "6 out of 6" in told[-1]["taught"] and "Only the name" in told[2]["teach"]
    him = voice_worker.Likeness(lambda s: [1.0, 0.0] if len(s) > 1000 else [0.0, 1.0], str(path))
    assert him([0] * 16000) and not him([0] * 900) and him.also == ("clot", "flawed")


def test_what_it_says_while_thinking_fits_and_is_never_the_same_twice():
    said = [voice.meanwhile("move my research back") for _ in range(6)]
    assert all(a != b for a, b in zip(said, said[1:])) and "On it." not in said
    assert voice.meanwhile("what's on my screen") != voice.meanwhile("hmm")


# --- less of everything ---

def test_the_chat_does_not_open_by_itself(qtbot, monkeypatch, worker):
    from qt_ui import coach_card
    monkeypatch.setattr(coach_card, "_window", None)
    monkeypatch.setattr(coach_card, "_line", None)
    coach.say("claude", "You've been on that for a while.")
    coach_card.show_message(coach.thread()[-1], spoken=True)
    assert coach_card._window is None and coach_card._line is None
    coach_card.show_message(coach.thread()[-1])
    line = coach_card._line
    qtbot.addWidget(line)
    assert coach_card._window is None and line.isVisible() and line.text() == "You've been on that for a while."
    qtbot.mouseClick(line, __import__("PySide6.QtCore", fromlist=["Qt"]).Qt.LeftButton)
    qtbot.addWidget(coach_card._window)
    assert coach_card._window.isVisible() and not line.isVisible()


def test_it_does_not_repeat_what_he_is_doing(day):
    title, ask = "USACO review: Three Logos", "He wrote to you: when did Leonardo da Vinci die?\nAnswer him"
    answer = "May 2, 1519, in France. Now Three Logos from a blank file. You have about 15 minutes left."
    now = coach.datetime.now()
    assert coach._no_nagging(answer, ask, title, now) == answer              # the first time in a while is fine
    coach.say("claude", "Three Logos from a blank file, 16 minutes left.", now)
    assert coach._no_nagging(answer, ask, title, now) == "May 2, 1519, in France."
    assert coach._no_nagging("15 minutes left.", "He wrote to you: how long do I have?\n", title, now) == "15 minutes left."
    assert coach._no_nagging("Three Logos is done then.", "He wrote to you: ok finished three logos\n", title, now)


# --- his screens ---

def test_it_looks_at_every_screen_and_keeps_nothing(day, monkeypatch):
    import os
    import screens
    from PIL import Image
    grabbed, seen = [], []
    monkeypatch.setattr(screens, "_private", lambda: "")
    real = screens.take
    monkeypatch.setattr(screens, "take", lambda: real(
        grab=lambda bbox, all_screens: grabbed.append(bbox) or Image.new("RGB", (2560, 1440)), rectangles=lambda: [(-1920, 0, 0, 1080), (0, 0, 2560, 1440)]))

    def put(folder, text, look=None):
        seen.append((text, sorted(os.listdir(look)), look))
        return True, "A compile error on line 4."
    assert assistant.handle("what's wrong here on my screen", put=put) == ("A compile error on line 4.", True)
    text, files, look = seen[0]
    assert files == ["screen1.jpg", "screen2.jpg"] and "2 screens, left to right" in text and len(grabbed) == 2 and not os.path.exists(look)
    reply = '```carmen\n[{"do":"see_screens"}]\n```'
    assert assistant.handle("help me with this error", on_gui=lambda w: w(), put=lambda f, t: (True, reply),
                            step=lambda f, t, look=None: seen.append((t, sorted(os.listdir(look)), look)) or (True, "Missing a semicolon.")) == ("Missing a semicolon.", True)
    assert len(seen) == 2 and not os.path.exists(seen[1][2])


def test_it_does_not_look_past_a_password_manager(day, monkeypatch):
    import screens
    monkeypatch.setattr(screens, "_private", lambda: "KeePass.exe")
    assert "KeePass.exe is open" in assistant.handle("can you see my screen", put=lambda *a, **k: pytest.fail("asked"))[0]


@pytest.mark.parametrize("text, yes", [("what's on my screen?", 1), ("can you see this", 1), ("look at both monitors", 1), ("how much screen time today", 0),
                                       ("move calc back", 0), ("what is the capital of France", 0), ("when did Leonardo da Vinci die?", 0)])
def test_when_it_looks(text, yes):
    import screens
    assert screens.wanted(text) == bool(yes)


# --- without the name ---

@pytest.mark.parametrize("said, kind", [
    ("What do I have after dinner?", "sure"), ("Move calc on my schedule to five", "sure"), ("Remind me to email Mr. Lee", "sure"),
    ("When did Leonardo da Vinci die?", "maybe"), ("Can you pass me the remote?", "maybe"), ("Okay, search for two pointers.", "maybe"),
    ("I think my schedule is pretty bad", ""), ("Yeah that was crazy", ""), ("He said he would come later", ""), ("What?", ""), ("", ""),
    ("are you there?", "sure"), ("can you hear me?", "sure"), ("I'm done with the packet", "maybe"), ("make it tomorrow", "maybe")])
def test_what_could_be_for_claude(said, kind):
    assert wake.request(said) == kind


def test_without_the_name_only_his_own_questions_get_through():
    class Him:
        known, him = True, True

        def __call__(self, samples):
            return self.him
    e, told, _, now = ears("when did Leonardo die?", "so that was fun", "when did he die?", "what do I have next?", "is it raining now?")
    e.like_him = Him()
    long = [0] * 32000
    e.hear(long)                                 # switched off: nothing
    e._write = lambda s: "help me out here, Claude."
    e.hear(long)                                 # unless he names it at the end
    assert told == [{"heard": "help me out here"}]
    texts = ["so that was fun", "x"]
    e._write = lambda s: texts.pop(0)
    e.guess = True
    e.hear(long)                                 # not a question
    e.like_him.him = False
    e.hear(long)                                 # somebody else: not even written down further
    e.like_him.him = True
    told.clear()
    e._write = lambda s: "what do I have next?"
    e.hear(long)
    e.like_him.known = False
    e.hear(long)                                 # nobody taught it a voice yet
    assert told == [{"guess": "what do I have next?", "kind": "sure"}]


@pytest.mark.parametrize("said, rest", [
    ("Help me out here, Claude.", "Help me out here"), ("No man, I'm p no, Claude, I'm not downloading one.", "No man, I'm p no I'm not downloading one."),
    ("Carmen, what's next?", "what's next?"), ("I told Claude about it", None), ("Claude said it was fine", None), ("I was using Claude Code", None), ("the cloud", None)])
def test_the_name_counts_anywhere_in_the_sentence(said, rest):
    assert wake.called(said) == rest


@pytest.fixture
def guessing(worker, monkeypatch, tmp_path):
    answered = []
    monkeypatch.setattr(voice, "FOLDER", str(tmp_path))
    monkeypatch.setattr(voice, "heard", answered.append)
    monkeypatch.setattr(voice, "settings", lambda: {"speak": True, "listen": True, "guess": True, "speed": 1.3, "voice": "Heart"})
    monkeypatch.setattr(voice, "_guesses", {"day": "", "count": 0, "answered": -1e9, "last": "", "waiting": None})
    monkeypatch.setattr(voice, "_lately", [])
    return answered


def test_it_answers_only_when_it_was_meant_and_never_in_a_call(guessing):
    asked, quiet = [], lambda: False

    def reply(was):
        return lambda text, overheard: asked.append((text, overheard)) or was
    assert not voice.guessed("so that was fun", "", reply(True), quiet, now=100) and not asked       # nothing to go on, nothing sent
    assert not voice.guessed("Can you pass the salt?", "maybe", reply(False), quiet, now=110)
    assert voice.guessed("When did Leonardo die?", "maybe", reply(True), quiet, now=120)
    assert "Can you pass the salt?" in asked[-1][1] and "a moment ago" not in asked[-1][1]
    assert voice.guessed("no the other one", "", reply(True), quiet, now=150)                       # still talking to it
    assert "a moment ago" in asked[-1][1]
    assert voice.guessed("What do I have next?", "sure", None, quiet, now=300) and guessing == ["What do I have next?"]
    assert not voice.guessed("What do I have next?", "sure", None, lambda: True, now=900)
    assert [what[:10].replace("answered i", "answered") for _, _, what in voice.lately()] == ["left alone", "left alone", "answered", "answered", "answered", "left alone"]


def test_it_learns_from_being_wrong(guessing):
    asked, quiet = [], lambda: False
    reply = lambda text, overheard: asked.append(overheard) or True
    voice.guessed("Can you grab that?", "maybe", reply, quiet, now=10)
    voice._event({"stop": True, "said": "not you"})
    voice.guessed("move the calc thing to five", "maybe", lambda t, overheard: False, quiet, now=200)
    voice._event({"heard": "move the calc thing to five"})
    assert voice._learned() == {"yes": ["move the calc thing to five"], "no": ["Can you grab that?"]}
    voice.guessed("What is a monoid?", "maybe", reply, quiet, now=400)
    assert "Can you grab that?" in asked[-1] and "move the calc thing" in asked[-1]


def test_are_you_there_is_answered_at_once(worker):
    voice.heard("are you there?", reply=lambda t: pytest.fail("asked"))
    assert coach.thread()[0]["text"] == "are you there?" and coach.thread()[1]["who"] == "claude" and any("say" in line for line in worker.stdin.lines)


def test_what_was_not_for_it_leaves_no_trace(day):
    class Idle:
        def get_status(self):
            return {"isActive": False}
    assert coach.reply("pass the salt", Idle(), NOW, lambda *a, **k: {"ignore": True}, overheard="maybe not you") is False
    assert coach.thread() == []
    assert coach.reply("is calc done", Idle(), NOW, lambda *a, **k: {"say": "At four.", "done": True}, overheard="maybe not you") is True
    assert [m["who"] for m in coach.thread()] == ["me", "claude"]


def test_the_same_advice_is_not_given_twice_in_new_words(day):
    now = coach.datetime.now()
    coach.say("claude", "Moved Three Logos to 18:13, and that's the last push. It's the one problem that beat you, so finish the game and open a blank file.", now)
    said = "Nice, 3-3 against an aimbot is a win. Now close the game, Three Logos is at 18:13 and it's the one problem that beat you."
    assert coach._not_again(said, now) == "Nice, 3-3 against an aimbot is a win."
    assert coach._not_again("Moved it to 19:00. Physics slides to 19:30 too.", now) == "Moved it to 19:00. Physics slides to 19:30 too."


def test_the_voice_window_shows_what_it_did_and_takes_corrections(qtbot, guessing):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QPushButton
    from qt_ui import voice_panel
    voice._wrote("is it cold outside", "left alone: Claude thought it wasn't for it")
    voice._wrote("", "not your voice (0.31)")
    panel = voice_panel.VoiceTab()
    qtbot.addWidget(panel)
    panel.show()
    wrong = [b for b in panel.findChildren(QPushButton) if b.text() == "Was for it"]
    assert len(wrong) == 1
    qtbot.mouseClick(wrong[0], Qt.LeftButton)
    assert voice._learned()["yes"] == ["is it cold outside"]


def test_last_spoken_survives_a_relaunch_and_never_keeps_what_it_overheard(monkeypatch):
    monkeypatch.setattr(voice, "_lately", [])
    voice._remember("you", "move calc back")
    voice._remember("carmen", "Done.")
    voice._remember("carmen", "It's at six.")
    voice._wrote("so then he told me", "left alone: not for it")
    assert [(r["who"], r["text"]) for r in voice.spoken()][:2] == [("you", "move calc back"), ("carmen", "Done. It's at six.")]
    assert "told me" not in open(voice.SPOKEN, encoding="utf-8").read()


@pytest.mark.parametrize("said", ["shut up", "can you just shut the fuck up bro", "shut up, shut up", "dude stop talking", "stop, stop"])
def test_telling_it_to_shut_up_counts_however_it_is_put(said):
    assert wake.is_stop(said)


def test_after_shut_up_nothing_is_said_until_he_talks_to_it(monkeypatch):
    sent = []
    monkeypatch.setattr(voice, "_send", lambda **o: sent.append(o) or True)
    monkeypatch.setattr(voice, "cut_off", lambda: None)
    monkeypatch.setitem(voice._state, "hushed", False)
    voice._event({"stop": True, "said": "shut up", "over": True})
    assert not voice._say("And another thing.") and not any("say" in o for o in sent)
    voice._event({"woke": True})
    assert any("say" in o for o in sent)


def test_skipping_a_song_says_nothing(monkeypatch):
    import coach, instant
    said = []
    monkeypatch.setattr(coach, "say", lambda who, text, *a, **k: said.append(who))
    monkeypatch.setattr(instant, "find", lambda text: ("music", lambda: ""))
    assert coach._quick_reply("next song", None, None) is True and said == ["me"]
