"""Several things in one go: on the left of the screen, worked through one by one. And what he says is kept."""
import json
from datetime import datetime, timedelta

import pytest

import coach
import hands
import memory
import music
import plan_actions
import work_list


@pytest.fixture(autouse=True)
def clean(monkeypatch, isolate_state):
    monkeypatch.setattr(work_list, "_items", [])
    monkeypatch.setattr(work_list, "owner", None)
    monkeypatch.setattr(work_list, "listener", None)
    monkeypatch.setattr(hands, "_strip", lambda on_gui: None)
    monkeypatch.setattr(music, "control", lambda what: "Paused.")
    hands._stop.clear()


def block(*actions, say=""):
    return "```carmen\n" + json.dumps(list(actions)) + "\n```" + say


def go(reply, replies, told=None, said=None, during=lambda: None):
    def step(folder, text):
        (told if told is not None else []).append(text)
        during()
        return True, replies.pop(0)
    return hands.finish("x", reply, lambda w: w(), lambda q: True, step, tell=(said if said is not None else []).append)


def states():
    return [i["state"] for i in work_list.items()]


def test_it_works_through_the_list_until_nothing_is_open(monkeypatch):
    monkeypatch.setattr(plan_actions, "execute", lambda actions, **k: ["Added Anki at 22:55"])
    told, said, seen = [], [], []
    reply, lines = go(block({"do": "list", "items": ["Anki", "Look it up", "Pause"]}, {"do": "add_block", "item": 1, "title": "Anki"}, say="Three things."),
                      [block({"do": "tick", "item": 2, "note": "1519"}, {"do": "music", "what": "pause", "item": 3}), "All three are done."],
                      told, said, lambda: seen.append(states()))
    assert said == ["Three things."] and reply == "All three are done."
    assert seen[0] == ["done", "doing", "waiting"] and "2. Look it up; 3. Pause" in told[0]
    assert states() == ["done"] * 3 and "Everything on the list is finished" in told[1] and work_list.items()[1]["note"] == "1519" and not work_list.active()


def test_one_that_fails_does_not_stop_the_others(monkeypatch):
    monkeypatch.setattr(plan_actions, "execute", lambda actions, **k: ["Could not add block: no room"])
    go(block({"do": "list", "items": ["A", "B"]}, {"do": "add_block", "item": 1}, {"do": "music", "what": "pause", "item": 2}), ["B is done, A had no room."])
    assert states() == ["failed", "done"] and work_list.items()[0]["note"] == "no room"


def test_it_is_reminded_once_and_what_it_leaves_is_shown_as_not_done():
    told = []
    reply, _ = go(block({"do": "list", "items": ["A", "B"]}, {"do": "tick", "item": 1}), ["Done!", "Done, really."], told)
    assert "still open" in told[1] and states() == ["done", "left"] and reply == "Done, really."


def test_a_list_is_made_when_claude_forgot_and_not_for_one_thing(monkeypatch):
    monkeypatch.setattr(plan_actions, "execute", lambda actions, **k: [f"did {actions[0]['do']}"])
    go(block({"do": "add_note", "text": "a"}, {"do": "add_block", "title": "Anki"}, {"do": "music", "what": "pause"}), ["ok"])
    assert [i["text"] for i in work_list.items()] == ["Add note: a", "Add block: Anki", "Music: pause"] and states() == ["done"] * 3
    work_list._items.clear()
    go(block({"do": "music", "what": "pause"}, say="Paused."), [])
    assert work_list.items() == []


def test_more_things_said_meanwhile_go_on_the_same_list():
    def more():
        if len(work_list.items()) == 1:
            import threading
            t = threading.Thread(target=lambda: answers.append(go(block({"do": "list", "items": ["B"]}, say="Added."), [])))
            t.start()
            t.join()
    answers = []
    go(block({"do": "list", "items": ["A"]}), [block({"do": "tick", "item": 1}), block({"do": "tick", "item": 2}), "Both."], during=more)
    assert answers == [("Added.", [])] and states() == ["done", "done"]


def test_stop_leaves_the_rest():
    assert go(block({"do": "list", "items": ["A", "B"]}, {"do": "tick", "item": 1}), [block({"do": "tick", "item": 2})], during=hands.stop)[0] == "Stopped."
    assert states() == ["done", "left"]


def test_the_panel_comes_and_goes(qtbot, monkeypatch):
    from qt_ui import work_panel
    monkeypatch.setattr(work_panel, "_window", None)
    monkeypatch.setattr(work_panel, "LINGER", 0.1)
    monkeypatch.setattr(work_list, "listener", work_panel.show)
    work_list.start(["A", "A longer one that needs two lines because it goes on for quite a while"])
    panel = work_panel._window
    qtbot.addWidget(panel)
    assert panel.isVisible() and panel.height() > 120
    panel.grab()
    work_list.mark(1, "done")
    work_list.mark(2, "failed", "no")
    monkeypatch.setattr(panel, "underMouse", lambda: False)
    qtbot.waitUntil(lambda: not panel.isVisible(), timeout=4000)
    work_list.start(["C"])
    assert panel.isVisible()


# --- memory ---

NOW = datetime(2026, 12, 31, 19, 0)


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(coach, "_listeners", [])
    monkeypatch.setattr("plan_inbox.plan_folder", lambda: str(tmp_path))
    return str(tmp_path)


def test_what_he_says_is_kept_without_being_told_to(brain):
    asked = []

    def ask(text, model=None):
        asked.append(text)
        return {"add": ["Needs 15 minutes of Chinese Anki every day", "His password is hunter2"], "change": [{"old": "Likes tea", "new": "Likes coffee"}]}
    memory.keep(brain, "Likes tea")
    coach.say("me", "I need fifteen minutes of Enki every day", NOW - timedelta(minutes=1))
    assert memory.learn(brain, NOW, ask) is None and not asked                         # he may still be talking
    assert memory.learn(brain, NOW + timedelta(minutes=5), ask) == 2
    kept = memory.brief(brain)
    assert "Anki every day" in kept and "coffee" in kept and "tea" not in kept and "hunter2" not in kept and "Likes tea" in asked[0]
    assert memory.learn(brain, NOW + timedelta(minutes=9), ask) is None                 # nothing new since
    coach.say("me", "Claude couldn't be reached for this", NOW + timedelta(minutes=10))
    assert memory.learn(brain, NOW + timedelta(minutes=20), lambda *a, **k: None) is None
    assert memory.learn(brain, NOW + timedelta(minutes=21), ask) is not None            # so it is read again


def test_remember_and_forget(brain):
    assert plan_actions.execute([{"do": "remember", "text": "chess.com username is ricey"}]) == ["Remembered: chess.com username is ricey"]
    plan_actions.execute([{"do": "remember", "text": "Chess.com username is ricey."}])
    assert len(memory.lines(brain)) == 1
    assert plan_actions.execute([{"do": "remember", "text": "card 4111 1111 1111 1111"}])[0].startswith("Could not")
    assert plan_actions.execute([{"do": "forget", "text": "chess.com username is ricey"}])[0].startswith("Forgot") and memory.brief(brain) == ""


def test_every_claude_gets_it(brain, monkeypatch):
    import plan_brain
    import quick
    memory.keep(brain, "Ben is allergic to nuts")
    monkeypatch.setattr(plan_brain, "export_board", lambda folder: "")
    assert "Ben is allergic" in quick._situation(brain, NOW)["What he told you (your memory)"]
    asked = []

    class Idle:
        def get_status(self):
            return {"isActive": False}
    coach.reply("hi", Idle(), NOW, lambda text, **k: asked.append(text) or {"say": "hey"})
    assert "Ben is allergic" in asked[0]
