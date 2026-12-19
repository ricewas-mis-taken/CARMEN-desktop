"""On break: reviews move once, the streak and score wait, ending early brings reviews back."""
from datetime import date, timedelta

import pytest

pytest.importorskip("PySide6")

import breaks
import config
import review_store
import score_store
import tasks_store
from qt_ui import break_dialog, home_tab

TODAY = date.today()


@pytest.fixture(autouse=True)
def isolated(isolate_config, isolate_review_db, isolate_state):
    pass


def _problem(due):
    topic = review_store.create_topic(f"T {due} {len(review_store.list_topics())}")
    subject = review_store.create_subject(topic["id"], "S", f"#5B8D{len(review_store.list_topics()):02d}")
    made = review_store.create_problem(topic["id"], subject["id"], "p", stars=3,
                                       description_type="text", description_text="x")
    conn = review_store._get_conn()
    conn.execute("UPDATE review_problems SET next_review_date = ? WHERE id = ?", (due.isoformat(), made["id"]))
    conn.commit()
    return made["id"]


def _due(problem_id):
    return date.fromisoformat(review_store.get_problem(problem_id)["nextReviewDate"][:10])


def test_start_moves_reviews_once_and_ending_early_brings_them_back():
    pid = _problem(TODAY - timedelta(days=4))
    assert breaks.start(TODAY + timedelta(days=6)) == 1
    assert _due(pid) == TODAY + timedelta(days=3)          # +7: still just as overdue afterwards
    assert breaks.active() == (TODAY, TODAY + timedelta(days=6))
    assert breaks.start(TODAY + timedelta(days=9)) is None and _due(pid) == TODAY + timedelta(days=3)
    assert breaks.end_now()
    assert _due(pid) == TODAY - timedelta(days=4) and breaks.active() is None


def test_a_booked_break_moves_reviews_on_its_first_day_only_once():
    pid = _problem(TODAY + timedelta(days=1))
    first, last = TODAY + timedelta(days=5), TODAY + timedelta(days=7)
    assert breaks.start(last, first) == 0 and breaks.upcoming() == (first, last)
    assert breaks.apply_due() == 0 and _due(pid) == TODAY + timedelta(days=1)
    pid2 = _problem(first)
    assert breaks.apply_due(first) == 2 and _due(pid2) == first + timedelta(days=3)
    assert breaks.apply_due(first) == 0 and _due(pid2) == first + timedelta(days=3)


def test_cancelling_a_booked_break_moves_nothing():
    pid = _problem(TODAY)
    breaks.start(TODAY + timedelta(days=4), TODAY + timedelta(days=2))
    assert breaks.end_now() and breaks.upcoming() is None and _due(pid) == TODAY


def test_another_computers_break_is_never_applied_here():
    pid = _problem(TODAY)
    config.update_config(lambda c: c.update(breaks=[
        {"start": TODAY.isoformat(), "end": TODAY.isoformat(), "by": "elsewhere", "shifted": False}]))
    assert breaks.apply_due() == 0 and _due(pid) == TODAY


def test_no_planning_nudge_for_a_day_off(monkeypatch):
    import plan_prompt
    from datetime import datetime
    seen = []
    monkeypatch.setattr(plan_prompt, "due_nudge", lambda now, sent, has, enabled=True, around=True: seen.append(enabled))
    monkeypatch.setattr(plan_prompt.shutdown_model, "note_active", lambda now: None)
    breaks.start(TODAY + timedelta(days=3))
    plan_prompt.tick(datetime.combine(TODAY, datetime.min.time()).replace(hour=21))
    assert seen == [False]


def test_streak_survives_a_break():
    days = [(TODAY - timedelta(days=i), 0 if 1 <= i <= 3 else 30) for i in range(5, -1, -1)]
    away = {TODAY - timedelta(days=i) for i in (1, 2, 3)}
    assert home_tab.streak_days(days, away.__contains__) == 3
    assert home_tab.streak_days(days) == 1


def test_no_goal_and_no_score_on_a_day_off():
    task = tasks_store.create_task({"name": "Math", "lockMode": "soft", "dailyMinutes": 60})
    breaks.start(TODAY)
    assert tasks_store.required_minutes_for_date(task, TODAY) == 0
    data = {"events": []}
    assert score_store._settle_day(data, TODAY, [task], [], lambda _d: [(1, TODAY)], tasks_store) == 0
    assert not data["events"]


def test_breaks_from_another_computer_are_cleaned():
    good = {"start": "2026-01-01", "end": "2026-01-03"}
    assert config._clean_shared_settings({"breaks": [good, {"start": 5}, "x"]})["breaks"] == [good]


def test_dialog_picks_a_last_day(qtbot):
    dialog = break_dialog.BreakDialog()
    qtbot.addWidget(dialog)
    dialog.pick(3)
    dialog.calendar._click(dialog.calendar.first.addDays(4))
    dialog.calendar._click(dialog.calendar.first.addDays(2))
    assert dialog.first_day() == TODAY + timedelta(days=4)          # an earlier second click starts over
    dialog.calendar.set_span(dialog.calendar.minimumDate(), dialog.calendar.minimumDate())
    dialog.pick(3)
    assert dialog.last_day() == TODAY + timedelta(days=2) and "3 days off" in dialog._summary.text()


def test_ending_elsewhere_still_moves_the_days_already_taken(monkeypatch):
    pid = _problem(TODAY)
    first, last = TODAY + timedelta(days=1), TODAY + timedelta(days=9)
    breaks.start(last, first)
    booker = config.load_config()["breaks"][0]["by"]
    monkeypatch.setattr(breaks.device_id, "get_device_id", lambda: "other-computer")
    assert breaks.end_now(first + timedelta(days=3))
    monkeypatch.setattr(breaks.device_id, "get_device_id", lambda: booker)
    assert breaks.apply_due(first + timedelta(days=4)) == 1
    assert _due(pid) == TODAY + timedelta(days=3)
