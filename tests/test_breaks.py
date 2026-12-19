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
    topic = review_store.create_topic("T")
    subject = review_store.create_subject(topic["id"], "S", "#5B8DEF")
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
    assert dialog.last_day() == TODAY + timedelta(days=2) and "3 days off" in dialog._summary.text()
