import json
from datetime import datetime, timedelta

import pause_judge
import plan_inbox
import teach

NOW = datetime(2027, 1, 4, 18, 0)


def block(i, start, end):
    return {"id": i, "title": i, "todo": "t", "start": NOW.replace(hour=start[0], minute=start[1]),
            "end": NOW.replace(hour=end[0], minute=end[1]), "sites": [], "apps": []}


def entry():
    mark = lambda kind, minute, **extra: {"kind": kind, "timestamp": f"2027-01-04T17:{minute:02d}:00", **extra}
    return {"source": "plan", "eventTitle": "calc", "startTime": "2027-01-04T17:00:00",
            "endTime": "2027-01-04T17:50:00",
            "violationLog": [mark("pause", 10, pauseNote="youtube"), mark("resume", 30)]}


def test_counts_paused_time_and_reasons():
    assert pause_judge.pauses(entry()) == (1200, ["youtube"])


def test_makeup_lands_in_the_first_gap_that_fits():
    blocks = [block("calc", (17, 0), (17, 50)), block("phys", (18, 15), (19, 0))]
    added = pause_judge.add_makeup(blocks, "calc", 20, NOW)[-1]
    assert (added["start"].hour, added["start"].minute) == (19, 0) and added["todo"] == "t"
    assert pause_judge.add_makeup(blocks, "calc", 8, NOW)[-1]["start"] == NOW + timedelta(minutes=6)
    assert pause_judge.add_makeup(blocks, "calc", 600, NOW) is None


def test_judged_once_and_retried_when_claude_is_unreachable(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(pause_judge, "STATE_PATH", str(tmp_path / "judged.json"))
    monkeypatch.setattr(pause_judge, "_tried", {})
    assert pause_judge.check(NOW, [entry()], ask_fn=lambda *a: None) == []
    later = NOW + timedelta(minutes=11)
    said = pause_judge.check(later, [entry()], ask_fn=lambda *a: (20, "drifting"))
    assert said == ["20 min of free time goes to make-up. drifting"]
    plan = json.loads(next(tmp_path.glob("plan-*.json")).read_text())
    assert plan["blocks"][-1]["title"] == "Make-up: calc"
    assert pause_judge.check(later, [entry()], ask_fn=lambda *a: (20, "x")) == []


def test_teaching_chat_link_carries_the_topic_and_the_brain():
    opened = []
    teach.open_chat("work & energy", open_url=opened.append)
    assert opened[0].startswith("https://claude.ai/new?q=Teach%20me%20this%3A%20work%20%26%20energy")
    assert "Obsidian" in teach.prompt("x")


def test_pausing_a_planned_block_shortens_it_and_it_ends_on_time(isolate_state, isolate_config):
    import session_manager
    session_manager.start_session(50, "soft", [], [], source="plan", event_title="calc")
    end = session_manager.get_status()["endTime"]
    session_manager.pause_session("interrupted", "snack")
    session_manager.resume_session()
    assert session_manager.get_status()["endTime"] == end
    session_manager.pause_session("interrupted", "snack")
    session_manager._state["endTime"] = (datetime.now() - timedelta(seconds=1)).isoformat()
    assert session_manager.get_status()["isActive"] is False


def test_a_paused_block_that_was_moved_is_dropped(isolate_state, isolate_config):
    import session_manager
    session_manager.start_session(50, "soft", [], [], source="plan", event_title="calc")
    session_manager.pause_session("interrupted", "mom")
    end = datetime.fromisoformat(session_manager.get_status()["endTime"])
    plan_inbox._drop_moved(session_manager, [{"title": "calc", "end": end}])
    assert session_manager.get_status()["isActive"]
    plan_inbox._drop_moved(session_manager, [{"title": "calc", "end": end + timedelta(minutes=30)}])
    assert not session_manager.get_status()["isActive"]


def test_makeup_splits_across_gaps():
    blocks = [block("calc", (17, 0), (17, 50)), block("phys", (18, 30), (23, 0))]
    added = pause_judge.add_makeup(blocks, "calc", 40, NOW)[len(blocks):]
    assert [int((b["end"] - b["start"]).total_seconds() // 60) for b in added] == [24, 16]
