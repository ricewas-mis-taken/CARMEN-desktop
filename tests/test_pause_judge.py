import json
from datetime import datetime, timedelta

import pause_judge
import plan_inbox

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




def test_an_unblock_is_judged_once_and_taken_from_free_time(monkeypatch, tmp_path):
    import plan_brain
    saved, asked = [], []
    monkeypatch.setattr(pause_judge, "STATE_PATH", str(tmp_path / "judged.json"))
    monkeypatch.setattr(pause_judge, "_tried", {})
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(plan_brain, "current_blocks", lambda *a: [])
    monkeypatch.setattr(plan_brain, "save_plan", lambda folder, blocks, now: saved.extend(blocks))
    done = {"source": "manual", "startTime": "2027-01-04T16:00:00", "endTime": "2027-01-04T16:50:00",
            "domainWhitelistAdditions": [{"domain": "youtube.com", "reason": "idk"}]}

    def judge(title, items):
        asked.append(items)
        return 10, "not needed"

    for _ in range(2):
        pause_judge.check(now=NOW, history=[done], unblock_fn=judge)
    assert asked == [[{"opened": "youtube.com", "reason": "idk"}]]
    assert int((saved[0]["end"] - saved[0]["start"]).total_seconds()) == 600


def test_unblocking_is_never_refused(isolate_state, isolate_config):
    import api_server
    import config
    import session_manager
    session_manager.start_session(30, "soft", [], [])
    client = api_server.app.test_client()
    headers = {"X-Carmen-Token": config.get_api_token()}
    for i in range(6):
        response = client.post("/whitelist/domains/add", json={"domain": f"a{i}.com", "reason": "x"},
                               headers=headers)
        assert response.status_code == 200


def test_make_up_never_lands_on_a_meal_or_after_the_night_is_free():
    day = NOW.replace(hour=12, minute=0)
    rest = [{"id": "l", "title": "Food: lunch", "start": day + timedelta(minutes=30), "end": day + timedelta(minutes=75)},
            {"id": "f", "title": "Free time: New Year's Eve", "start": day.replace(hour=20), "end": day.replace(hour=22)}]
    added = pause_judge.add_makeup(rest, "calc", 40, day + timedelta(minutes=20))[-1]
    assert added["start"] == day + timedelta(minutes=75)
    assert pause_judge.add_makeup(rest, "calc", 40, day.replace(hour=19, minute=40)) is None
