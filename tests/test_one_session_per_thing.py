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
