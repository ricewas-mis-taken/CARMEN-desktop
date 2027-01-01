"""Ended sessions of one thing can be brought back as a single paused one."""
from datetime import datetime, timedelta

import pytest

import session_history
import session_manager as sm
import tasks_store

pytestmark = pytest.mark.usefixtures("isolate_state")
NOW = datetime(2026, 12, 31, 18, 0)


def _entry(start, end, session_id, **extra):
    at = lambda clock: NOW.replace(hour=int(clock[:2]), minute=int(clock[3:])).isoformat()
    session_history.append_entry({"startTime": at(start), "endTime": at(end), "sessionId": session_id, "source": "plan",
                                  "eventTitle": "USACO review: Three Logos", "reviewProblemName": "Three Logos",
                                  "violationCount": 2, "violationLog": [], "lockMode": "hard", **extra})


def test_three_pieces_come_back_as_one_paused_session_with_all_their_time():
    _entry("15:50", "16:35", "a")
    _entry("16:35", "17:10", "b", carriedSeconds=600)
    _entry("17:12", "17:20", "c")
    status = sm.reopen_session("three logos", now=NOW)
    assert status["isActive"] and status["isPaused"] and status["violationCount"] == 6
    assert status["carriedSeconds"] == 600 and status["source"] == "review"
    assert tasks_store.worked_seconds(status["startTime"], NOW.isoformat(), status["violationLog"]) == 88 * 60
    assert session_history.load_all() == []
    assert len(session_history.entries_ended_after(None)) == 3     # the other computer still hears of it
    sm.end_session()
    assert len(session_history.load_all()) == 1


def test_nothing_to_bring_back_or_something_running_is_refused():
    with pytest.raises(ValueError):
        sm.reopen_session("three logos", now=NOW)
    _entry("15:50", "16:35", "a")
    sm.start_session(25, "soft", [], [])
    with pytest.raises(ValueError):
        sm.reopen_session("three logos", now=NOW)
    assert len(session_history.load_all()) == 1
