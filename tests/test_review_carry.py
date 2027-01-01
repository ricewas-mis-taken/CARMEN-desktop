"""A review left paused and started again (by hand or by its planned block) is one review."""
from datetime import datetime, timedelta

import pytest

import block_end
import session_history
import session_manager as sm

pytestmark = pytest.mark.usefixtures("isolate_state")


def _paused_review(minutes_worked):
    sm.start_session(60, "hard", [], [], source="review", event_id="t", event_title="usaco - Casework review",
                     review_problem_name="Three Logos", review_problem_id=40)
    sm._state["startTime"] = (datetime.now() - timedelta(minutes=minutes_worked)).isoformat()
    sm.pause_session()


def test_the_planned_block_for_a_waiting_review_takes_its_time():
    _paused_review(39)
    sm.start_session(45, "hard", [], [], source="plan", event_title="USACO review: Three Logos")
    assert sm.get_status()["parkedSessions"]          # not yet known to be the same review
    assert sm.set_review({"id": 40, "name": "Three Logos"})
    status = sm.get_status()
    assert not status["parkedSessions"] and 39 * 60 - 2 <= status["carriedSeconds"] <= 39 * 60 + 2
    assert session_history.load_all() == []             # its time shows once, in the session that took it
    [filed] = session_history.load_all(include_merged=True)
    assert filed["eventTitle"] == "usaco - Casework review"
    sm.end_session()
    entry = block_end.last_session()
    assert entry["carriedSeconds"] >= 39 * 60 - 2 and not sm.get_status()["isActive"]


def test_starting_the_same_review_again_takes_its_time_and_another_review_does_not():
    _paused_review(10)
    sm.start_session(30, "hard", [], [], source="review", review_problem_name="Other", review_problem_id=41)
    assert len(sm.get_status()["parkedSessions"]) == 1 and sm.get_status()["carriedSeconds"] == 0
    sm.pause_session()
    sm.start_session(30, "hard", [], [], source="review", review_problem_name="Three Logos", review_problem_id=40)
    status = sm.get_status()
    assert [p["reviewProblemId"] for p in status["parkedSessions"]] == [41]
    assert 10 * 60 - 2 <= status["carriedSeconds"] <= 10 * 60 + 2
