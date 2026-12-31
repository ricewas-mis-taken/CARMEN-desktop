import json
from datetime import datetime

import plan_inbox
import teach

NOW = datetime(2027, 1, 4, 18, 0)


def test_only_lesson_blocks_teach():
    assert teach.is_lesson({"title": "Physics: circular motion", "todo": "recall"})
    assert teach.is_lesson({"title": "Momentum", "todo": "learn the gaps"})
    assert not teach.is_lesson({"title": "Physics Final Review Packet", "todo": "Do as many problems as you can"})


def test_prompt_has_the_method_the_stop_time_and_the_note():
    text = teach.prompt("energy", NOW)
    for part in ("diagnostic", "18:00", "multiple choice and free response", "Another session: yes, N min"):
        assert part in text


def test_enter_only_goes_to_a_claude_browser_tab():
    pressed = []
    titles = iter(["Code - claude", "New chat - Claude - Google Chrome", "New chat - Claude - Google Chrome"])
    assert teach.send_when_ready(lambda: next(titles), lambda: pressed.append(1), lambda s: None)
    assert pressed == [1]
    assert not teach.send_when_ready(lambda: "Discord", lambda: pressed.append(1), lambda s: None)
    assert pressed == [1]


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
        teach.open_for_running(status, [block], NOW, path, lambda *a, **k: opened.append(a))
    assert len(opened) == 1
