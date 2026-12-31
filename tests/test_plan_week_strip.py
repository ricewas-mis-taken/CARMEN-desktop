import json
from datetime import date, timedelta

import plan_inbox
from qt_ui import plan_tab


def test_pressing_a_day_shows_its_plan_and_today_comes_back(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    day = date.today() + timedelta(days=2)
    (tmp_path / f"plan-{day}-0000.json").write_text(json.dumps({"date": str(day), "blocks": [
        {"id": "a", "title": "USACO full mock", "start": "10:00", "end": "13:00"},
        {"id": "b", "title": "Food: lunch", "start": "13:00", "end": "13:40"},
        {"id": "c", "title": "Physics: SHM", "start": "14:00", "end": "15:00"}]}), encoding="utf-8")
    tab = plan_tab.PlanTab()
    qtbot.addWidget(tab)
    tab.days.button(2).click()
    assert tab.sub.text() == "2 things, 4.0 hours of work"
    assert [b["title"] for b in tab.timeline._blocks] == ["USACO full mock", "Food: lunch", "Free time", "Physics: SHM"]
    assert tab.timeline.today is False and tab.timeline._first == 10
    tab.days.button(3).click()
    assert tab.sub.text() == "Nothing planned yet"
    tab.days.button(0).click()
    assert tab._day is None and tab.timeline.today is True


def test_changing_a_day_ahead_beats_the_file_already_there(tmp_path):
    from datetime import datetime

    import plan_brain
    day = datetime.combine(date.today() + timedelta(days=3), datetime.min.time())
    for title in ("first", "second"):
        plan_brain.save_plan(str(tmp_path), [{"id": "a", "title": title, "start": day.replace(hour=9),
                                              "end": day.replace(hour=10)}], day)
    assert plan_brain.current_blocks(str(tmp_path), day)[0]["title"] == "second"
