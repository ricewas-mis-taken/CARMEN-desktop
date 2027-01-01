"""Going back to the same thing the same day stays one session."""
import pytest

import session_history
import session_manager as sm
import tasks_store

pytestmark = pytest.mark.usefixtures("isolate_state")


def _go(title):
    sm.start_session(25, "soft", [], [], source="plan", event_title=title)


def test_three_starts_of_one_thing_end_as_one_entry():
    for _ in range(3):
        _go("Hoofball")
        sm.end_session()
    entries = session_history.load_all()
    assert len(entries) == 1
    assert tasks_store.worked_seconds(entries[0]["startTime"], entries[0]["endTime"], entries[0]["violationLog"]) < 5


def test_other_things_stay_apart():
    _go("Hoofball")
    sm.end_session()
    _go("Physics")
    sm.end_session()
    assert len(session_history.load_all()) == 2


def test_time_already_carried_forward_is_counted_once():
    from datetime import datetime
    at = lambda h: datetime.now().replace(hour=h, minute=0, second=0, microsecond=0).isoformat()
    session_history.append_entry({"startTime": at(0), "endTime": at(1), "sessionId": "a", "source": "review",
                                  "eventTitle": "Hoofball", "reason": sm.CARRIED, "violationLog": []})
    _go("Hoofball")
    assert sm.get_status()["carriedSeconds"] == 0 and sm.get_status()["startTime"] > at(1)[:11]
    assert session_history.load_all() == []


def test_history_page_shows_carried_time():
    from qt_ui import history_viewer
    entry = {"startTime": "2026-01-05T10:00:00", "endTime": "2026-01-05T10:10:00", "carriedSeconds": 600}
    assert history_viewer.worked_seconds(entry) == 1200
