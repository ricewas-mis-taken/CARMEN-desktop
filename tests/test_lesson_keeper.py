from datetime import datetime, timedelta

import pytest

import coach
import lesson_keeper
import plan_inbox

NOW = datetime.now().replace(microsecond=0)


@pytest.fixture(autouse=True)
def brain(tmp_path, monkeypatch):
    monkeypatch.setattr(lesson_keeper, "STATE_PATH", str(tmp_path / "private" / "l.json"))
    monkeypatch.setattr(lesson_keeper, "_live", set())
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "private" / "coach.json"))
    folder = tmp_path / "brain"
    folder.mkdir()
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(folder))
    return folder


def lesson(brain, until=30, closed=False):
    lesson_keeper.begin("s", str(brain), "Physics: springs", NOW + timedelta(minutes=until), NOW)
    lesson_keeper.heard("s", "claude", "What is k?")
    lesson_keeper.heard("s", "me", "stiffness")
    lesson_keeper.let_go("s", closed)


def note(brain, last="Another session: no"):
    (brain / "Lesson x.md").write_text(f"covered\n\n{last}\n", encoding="utf-8")


def test_every_word_is_in_the_brain_without_claude(brain):
    lesson(brain)
    text = next(brain.glob("Transcript *.md")).read_text(encoding="utf-8")
    assert "What is k?" in text and "stiffness" in text


def test_a_closed_lesson_gets_its_note_finished_and_is_retried_when_claude_is_away(brain):
    lesson(brain, closed=True)
    calls = []

    def away(folder, message, session, first):
        calls.append(message)
        return False, "limit"

    def works(folder, message, session, first):
        assert session == "s" and not first
        note(brain)
        return True, "saved"
    lesson_keeper.sweep(away, None, NOW, background=False)
    lesson_keeper.sweep(away, None, NOW + timedelta(seconds=60), background=False)
    assert len(calls) == 1 and "left without finishing" in calls[0]
    lesson_keeper.sweep(works, None, NOW + timedelta(minutes=6), background=False)
    assert lesson_keeper._load() == {}


def test_a_restart_in_the_middle_brings_the_lesson_back_and_after_the_block_only_saves(brain):
    lesson(brain)
    back = []
    lesson_keeper.sweep(None, lambda s, e: back.append((s, e["talk"])), NOW)
    lesson_keeper.sweep(None, lambda s, e: back.append(s), NOW)
    assert back == [("s", [["claude", "What is k?"], ["me", "stiffness"]])]
    lesson_keeper._live.clear()
    asked = []
    lesson_keeper.sweep(lambda *a: asked.append(a) or (True, ""), None, NOW + timedelta(hours=1), background=False)
    assert len(asked) == 1


def test_a_finished_note_is_left_alone(brain):
    lesson(brain, closed=True)
    note(brain, "Another session: yes, 20 min")
    lesson_keeper.sweep(lambda *a: 1 / 0, None, NOW, background=False)
    assert lesson_keeper._load() == {}


def test_the_window_asks_then_saves_when_he_walks_off(brain, qtbot):
    from qt_ui import lesson_window
    sent = []
    window = lesson_window.LessonWindow(str(brain), "Physics: springs", None,
                                        ask_fn=lambda f, m, s, first: sent.append(m) or (True, "What is k?"))
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: len(sent) == 1 and not window._busy)
    said = []
    window._say = lambda text, mine=False: said.append(text)
    start = datetime.now()
    for minutes in (5, 11, 12, 21, 22):
        window.check_in(start + timedelta(minutes=minutes))
        qtbot.waitUntil(lambda: not window._busy)
    assert len([s for s in said if "Still there?" in s]) == 1
    assert len(sent) == 2 and "Update the lesson note now" in sent[1]


STATUS = {"isActive": True, "sessionId": "s1", "eventTitle": "Calc"}


def test_walking_away_from_a_block_is_noticed_once_and_sorted_out_on_return(monkeypatch):
    monkeypatch.setattr(coach, "_lists", lambda: [])
    sessions = type("S", (), {"get_status": staticmethod(lambda: STATUS)})
    here, asked = coach.Presence(), []

    def tick(minute, idle, **extra):
        return here.tick(NOW + timedelta(minutes=minute), {**STATUS, **extra}, idle, sessions, ask)

    def ask(message, **_):
        asked.append(message)
        return None
    coach_away = [tick(0, 5), tick(5, 300), tick(11, 660), tick(20, 1200), tick(35, 2100, isActive=False), tick(36, 2)]
    assert coach_away == [None, None, "asked", None, None, "back"] and len(asked) == 1
    said = [m["text"] for m in coach.thread()]
    assert "gone quiet on Calc" in said[0] and "What happened?" in said[1] and len(said) == 2


def test_a_computer_he_is_not_using_and_an_open_lesson_say_nothing():
    here = coach.Presence()
    assert here.tick(NOW, STATUS, 3000) is None                      # never touched in this block: he is on the other one
    here.tick(NOW, STATUS, 2)
    assert here.tick(NOW, STATUS, 700, lesson_open=True) is None
    assert coach.thread() == []
