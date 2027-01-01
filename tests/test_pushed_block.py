"""A paused block pushed back a few minutes keeps its session; moved far off, it is filed."""
from datetime import datetime, timedelta

import pytest

import plan_inbox
import session_manager

pytestmark = pytest.mark.usefixtures("isolate_state")


@pytest.mark.parametrize("minutes, kept", [(3, True), (90, False)])
def test_paused_block_pushed_back(minutes, kept):
    now = datetime.now()
    session_manager.start_session(30, "soft", [], [], source="plan", event_title="Hoofball")
    session_manager.pause_session(note="food")
    start = now + timedelta(minutes=minutes)
    plan_inbox._drop_moved(session_manager, [{"title": "Hoofball", "start": start, "end": start + timedelta(minutes=30)}], now)
    status = session_manager.get_status()
    assert status["isActive"] is kept
    if kept:
        assert status["isPaused"] and status["secondsRemaining"] > 30 * 60
