import json
from datetime import datetime

import plan_inbox
import teach
from qt_ui import lesson_window

NOW = datetime(2027, 1, 4, 18, 0)


def test_only_lesson_blocks_teach():
    assert teach.is_lesson({"title": "Physics: circular motion", "todo": "recall"})
    assert teach.is_lesson({"title": "Momentum", "todo": "learn the gaps"})
    assert not teach.is_lesson({"title": "Physics Final Review Packet", "todo": "Do as many problems as you can"})


def test_prompt_has_the_method_the_stop_time_and_the_note():
    text = teach.prompt("energy", NOW)
    for part in ("diagnostic", "18:00", "multiple choice and free response", "Another session: yes, N min"):
        assert part in text


def test_the_lesson_window_sends_itself_and_keeps_one_session(qtbot, tmp_path):
    calls = []

    def fake(folder, message, session, first):
        calls.append((message, session, first))
        return True, "What is work?"

    window = lesson_window.LessonWindow(str(tmp_path), "Physics: energy", None, ask_fn=fake)
    qtbot.addWidget(window)
    qtbot.waitUntil(lambda: len(calls) == 1 and not window._busy)
    window.entry.setText("force times distance")
    window._typed()
    qtbot.waitUntil(lambda: len(calls) == 2 and not window._busy)
    assert "Physics: energy" in calls[0][0] and calls[0][2] and not calls[1][2] and calls[0][1] == calls[1][1]


def test_a_lesson_note_books_one_more_session(tmp_path, monkeypatch):
    import paths
    monkeypatch.setattr(paths, "private_path", lambda name: str(tmp_path / "private" / name))
    (tmp_path / "Lesson 2027-01-04 1700.md").write_text("covered\n\nAnother session: yes, 30 min\n")
    blocks = [{"id": "p", "title": "Physics: energy", "todo": "", "sites": [], "apps": [],
               "start": NOW.replace(hour=17), "end": NOW.replace(minute=0)}]
    said = []
    teach.book_follow_ups(str(tmp_path), NOW, blocks, notify=lambda *a: said.append(a))
    teach.book_follow_ups(str(tmp_path), NOW, blocks, notify=lambda *a: said.append(a))
    plan = json.loads(next(tmp_path.glob("plan-*.json")).read_text())
    assert plan["blocks"][-1]["title"] == "Learn more: Physics: energy" and len(said) == 1
    assert teach.is_lesson(plan["blocks"][-1])


def test_the_block_being_worked_on_gets_one_lesson_chat(tmp_path):
    block = {"id": "p", "title": "Physics final: gravitation + springs", "todo": "10 MC", "start": NOW,
             "end": NOW.replace(minute=50)}
    status = {"isActive": True, "isPaused": False, "source": "plan", "eventTitle": block["title"]}
    opened, path = [], str(tmp_path / "o.json")
    for _ in range(2):
        teach.open_for_running(status, [block], NOW, lambda *a, **k: opened.append(a), path)
    assert len(opened) == 1
