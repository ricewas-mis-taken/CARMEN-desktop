"""Nothing said under Ask Claude may be lost to a restart."""
from datetime import datetime, timedelta

import pytest

import plan_brain
import planner_chat
from qt_ui import plan_tab


@pytest.fixture
def page(qtbot, isolate_review_db, isolate_state, isolate_config, monkeypatch, tmp_path):
    monkeypatch.setattr(plan_tab.plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(plan_brain, "export_board", lambda folder: "- [8] Bio poster")

    def make():
        tab = plan_tab.PlanTab()
        qtbot.addWidget(tab)
        return tab
    return make


def shown(tab):
    return [tab.messages.itemAt(i).widget().text() for i in range(1, tab.messages.count())]


def test_the_talk_is_still_there_after_a_restart_and_keeps_its_own_session(page, qtbot, monkeypatch):
    calls = []
    monkeypatch.setattr(plan_brain, "ask_claude", lambda folder, message, resume, session=None, web=False: calls.append(
        (message, resume, session)) or (True, "Sure."))
    tab = page()
    tab._send("move calc")
    qtbot.waitUntil(lambda: "Sure." in shown(tab))
    again = page()
    assert shown(again)[-2:] == ["move calc", "Sure."]
    again._send("thanks")
    qtbot.waitUntil(lambda: len(calls) == 2 and not planner_chat.busy())
    assert "Bio poster" in calls[0][0] and not calls[0][1] and calls[1][1] and calls[0][2] == calls[1][2]


def test_a_question_cut_off_by_a_restart_is_asked_again_once(page, qtbot, monkeypatch):
    monkeypatch.setattr(plan_brain, "ask_claude", lambda *a, **k: (True, "Moved."))
    planner_chat.add("me", "move calc")
    planner_chat._change(waiting={"text": "move calc", "at": datetime.now().isoformat(), "tries": 1})
    tab = page()
    qtbot.waitUntil(lambda: shown(tab)[-1] == "Moved.")
    old = (datetime.now() - timedelta(hours=9)).isoformat()
    planner_chat._change(waiting={"text": "old one", "at": old, "tries": 1})
    tab.refresh()
    assert "old one" in shown(tab)[-1] and not planner_chat.busy()


def test_a_message_that_did_not_get_through_goes_back_in_the_box(page, qtbot, monkeypatch):
    monkeypatch.setattr(plan_brain, "ask_claude", lambda *a, **k: (False, "Claude did not answer."))
    tab = page()
    tab._send("move calc")
    qtbot.waitUntil(lambda: tab.entry.text() == "move calc")
    assert tab.send.isEnabled()


def test_open_lesson_is_always_there(page, monkeypatch):
    now = datetime.now()
    tab = page()
    assert not tab.lesson.isHidden() and "Pick something" in tab.lesson.toolTip()
    block = {"id": "p", "title": "Physics: springs", "todo": "", "start": now + timedelta(minutes=5),
             "end": now + timedelta(minutes=55), "sites": [], "apps": []}
    monkeypatch.setattr(plan_brain, "current_blocks", lambda folder, when=None: [block])
    tab.refresh()
    assert "springs" in tab.lesson.toolTip()
    from qt_ui import lesson_window
    opened = []
    monkeypatch.setattr(lesson_window, "show_for", lambda folder, b: opened.append(b["title"]))
    tab.lesson.click()
    assert opened == ["Physics: springs"]


def test_older_messages_come_back_from_the_brain_and_can_be_scrolled_to(page, qtbot, tmp_path):
    import lesson_keeper
    day = datetime(2026, 12, 31, 12, 56)
    for i in range(70):
        lesson_keeper.write_down(str(tmp_path), "Chat", "Today chat", "Lucas" if i % 2 == 0 else "Claude", f"line {i}\n\n- more", day)
    planner_chat._change(messages=[{"at": "2026-12-31T13:58:35", "who": "me", "text": "newest"}])
    tab = page()
    assert len(planner_chat.messages()) == 71 and planner_chat.messages()[0]["text"] == "line 0\n\n- more"
    assert shown(tab)[-1] == "newest" and "line 0\n\n- more" not in shown(tab) and not tab.earlier.isHidden()
    tab.earlier.click()
    assert shown(tab)[1] == "Tell me what changed, ask me to add things, start or end a session, or change anything on the board." or \
        "line 0\n\n- more" in shown(tab)
    texts = [t for t in shown(tab) if t.startswith("line")]
    assert texts == [f"line {i}\n\n- more" for i in range(70)] and tab.earlier.isHidden()
    page()
    assert len(planner_chat.messages()) == 71                      # brought back once


def test_claudes_bold_marks_are_not_shown_as_stars(page):
    tab = page()
    tab._say("**Tonight:** 2 ** 3")
    assert shown(tab)[-1] == "Tonight: 2 ** 3"
