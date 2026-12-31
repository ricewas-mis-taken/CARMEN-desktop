from datetime import datetime

import plan_actions
from qt_ui import day_timeline, plan_tab


def _block(i, start, end):
    return {"id": i, "title": i, "start": datetime(2027, 1, 4, *start), "end": datetime(2027, 1, 4, *end)}


def test_blocks_are_as_tall_as_they_are_long_and_overlaps_sit_side_by_side(qtbot):
    view = day_timeline.DayTimeline()
    qtbot.addWidget(view)
    view.now = datetime(2027, 1, 4, 9, 0)
    view.resize(600, 800)
    view.set_blocks([_block("a", (9, 0), (10, 0)), _block("b", (9, 30), (10, 0)), _block("c", (11, 0), (13, 0))])
    rects = {b["id"]: r for b, r in view.cards()}
    assert rects["c"].height() > rects["a"].height() > rects["b"].height()
    assert rects["a"].right() <= rects["b"].left() and rects["c"].width() > rects["a"].width()


def test_actions_change_carmen_and_deleting_asks(isolate_review_db, isolate_state, isolate_config):
    import board_store
    import session_manager
    text, actions = plan_actions.split(
        'Done.\n```carmen\n[{"do":"add_board","name":"Essay","importance":8},'
        '{"do":"start_session","minutes":25,"title":"Essay"},{"do":"delete_board","name":"essay"},'
        '{"do":"fly"}]\n```')
    assert text == "Done."
    lines = plan_actions.execute(actions)
    assert lines[2] == "Kept Essay" and lines[3].startswith("Could not fly")
    assert session_manager.get_status()["isActive"]
    assert [t["name"] for t in board_store.list_active_tasks()] == ["Essay"]
    plan_actions.execute([{"do": "end_session"}, {"do": "finish_board", "name": "Essay"}])
    assert not session_manager.get_status()["isActive"] and not board_store.list_active_tasks()


def test_the_chat_says_when_claude_is_typing(qtbot, isolate_review_db, isolate_state, isolate_config, monkeypatch,
                                             tmp_path):
    monkeypatch.setattr(plan_tab.plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(plan_tab.plan_brain, "ask_claude", lambda *a, **k: (True, "Hi."))
    tab = plan_tab.PlanTab()
    qtbot.addWidget(tab)
    with qtbot.waitSignal(tab.replied):
        tab._send("hello")
        assert not tab.typing.isHidden() and tab.typing.text().startswith("Claude is typing")
    qtbot.waitUntil(lambda: tab.typing.isHidden())
