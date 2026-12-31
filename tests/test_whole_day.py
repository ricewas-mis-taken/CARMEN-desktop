"""What a simulated day (random pauses, restarts, put offs, calls and plan changes) turned up on 2026-12-31."""
import json
from datetime import datetime, timedelta

import pytest

import block_end
import coach
import pause_judge
import plan_inbox
import schedule_inbox
import session_manager as sm
import teach

NOW = datetime.now().replace(hour=14, minute=20, second=0, microsecond=0)


def at(clock):
    hour, minute = clock.split(":")
    return NOW.replace(hour=int(hour), minute=int(minute))


def block(title, start, end, **extra):
    return {"id": title, "title": title, "todo": "", "start": at(start), "end": at(end), "sites": [], "apps": [], **extra}


def write(folder, name, *blocks):
    (folder / f"plan-{NOW:%Y-%m-%d}-{name}.json").write_text(json.dumps({"blocks": [
        {"id": b["id"], "title": b["title"], "start": f"{b['start']:%H:%M}", "end": f"{b['end']:%H:%M}"} for b in blocks]}),
        encoding="utf-8")


class Sessions:
    def __init__(self, title="Calc", start="14:00", end="14:50", paused=False, parked=()):
        self.ended, self.status = [], {"isActive": True, "isPaused": paused, "source": "plan", "eventTitle": title,
                                       "startTime": at(start).isoformat(), "endTime": at(end).isoformat(),
                                       "parkedSessions": list(parked)}

    def get_status(self):
        return dict(self.status)

    def end_session(self, _type, reason):
        self.ended.append(reason)
        self.status["isActive"] = False

    def set_end(self, end):
        self.status["endTime"] = end.isoformat()

    def end_parked_session(self, park_id, _type, reason):
        self.ended.append((park_id, reason))
        self.status["parkedSessions"] = []


def test_a_running_block_the_plan_dropped_lets_him_go(tmp_path):
    write(tmp_path, "0900", block("Calc", "14:00", "14:50"))
    s = Sessions()
    later = [block("Physics", "15:00", "15:50")]
    plan_inbox._drop_moved(s, later, NOW, str(tmp_path))
    assert s.ended == []                                          # this computer's plan is older than the session
    write(tmp_path, "1415", *later)
    plan_inbox._drop_moved(s, later, NOW, str(tmp_path))
    assert s.ended == [plan_inbox.MOVED]


def test_a_running_block_made_shorter_in_the_plan_ends_then(tmp_path):
    write(tmp_path, "1415", block("Calc", "14:00", "14:30"))
    s = Sessions()
    plan_inbox._drop_moved(s, plan_inbox.load_blocks(str(tmp_path), NOW), NOW, str(tmp_path))
    assert s.status["endTime"] == at("14:30").isoformat() and not s.ended


def test_a_block_another_session_ran_over_is_closed_at_its_end():
    s = Sessions("Other", parked=[{"parkId": "p", "source": "plan", "endTime": at("14:10").isoformat()},
                                  {"parkId": "q", "source": "review", "endTime": at("13:00").isoformat()}])
    plan_inbox._end_ran_over(s, NOW)
    assert s.ended == [("p", plan_inbox.RAN_OVER)]


def test_switching_back_to_a_block_does_not_make_it_longer(isolate_state):
    end = (datetime.now() + timedelta(minutes=50)).isoformat()
    sm.start_session(50, "hard", [], [], source="plan", event_title="Calc")
    sm.set_end(datetime.fromisoformat(end))
    sm.pause_session("aside")
    sm._state["frozenSecondsRemaining"] = 9000
    sm.start_session(20, "soft", [], [], source="task", event_title="School")
    sm.swap_with_parked()
    assert sm.get_status()["eventTitle"] == "Calc" and sm.get_status()["endTime"] == end


def test_two_blocks_with_one_id_stay_two(tmp_path):
    write(tmp_path, "0900", block("a", "14:00", "14:50", id="x"), block("b", "15:00", "15:50", id="x"))
    assert len({b["id"] for b in plan_inbox.load_blocks(str(tmp_path), NOW)}) == len(plan_inbox.load_blocks(str(tmp_path), NOW))


def test_an_appointment_moves_dinner_instead_of_eating_it():
    schedule_inbox._write({**schedule_inbox._cache(), "entries": [
        {"id": "i", "from": "public", "name": "Sam", "what": "interview", "status": "accepted", "date": f"{NOW:%Y-%m-%d}",
         "start": "18:00", "minutes": 60}]})
    out = schedule_inbox.apply([block("Food: dinner", "17:30", "19:00"), block("Packet", "19:00", "19:50")], NOW)
    assert [(b["title"][:8], f"{b['start']:%H:%M}", f"{b['end']:%H:%M}") for b in out] == [
        ("Appointm", "18:00", "19:00"), ("Food: di", "19:00", "19:45"), ("Packet", "19:45", "20:35")]


def test_make_up_time_is_not_made_up_twice_in_its_name_and_has_its_own_id():
    blocks = [block("Make-up: Calc", "14:00", "14:20", id="makeup-1426")]
    new = pause_judge.add_makeup(blocks, "Make-up: Calc", 15, NOW)
    assert new[-1]["title"] == "Make-up: Calc" and len({b["id"] for b in new}) == len(new)


def test_finishing_in_the_minute_it_began_leaves_no_sliver():
    new = block_end.break_until_next([block("Calc", "14:20", "15:10"), block("Bio", "15:20", "16:00")], NOW)
    assert [b["title"] for b in new] == ["BREAK (you earned it)", "Bio"]


@pytest.mark.parametrize("title", ["Make-up: Make-up: USACO review: Hoofball", "Finish: USACO review: Hoofball",
                                   "USACO review: Hoofball (the rest)", "USACO review: Hoofball, part 2", "Rest of USACO review: Hoofball"])
def test_the_rest_of_a_review_is_still_that_review(title):
    assert plan_inbox.plain_title(title) == "USACO review: Hoofball"


def test_names_that_only_look_like_the_rest_are_left_alone():
    for title in ("USACO review: Blocked Billboard II", "Finish", "TypeSense: recruit", "Physics: center of mass", "Restaurant"):
        assert plan_inbox.plain_title(title) == title
    assert teach.is_lesson({"title": "Make-up: Physics: springs"}) and not teach.is_lesson({"title": "Finish: Physics Final Review Packet"})


def test_a_mock_has_contest_rules_and_going_over_it_does_not():
    always = ["usaco.guide", "gemini.google.com", "github.com"]
    assert plan_inbox._sites(always, block("USACO full mock (hours 1-3)", "14:00", "15:00", sites=["usaco.org"])) == [
        "github.com", "usaco.org"]
    assert "claude.ai" in plan_inbox._sites(always, block("USACO: upsolve the mock", "14:00", "15:00"))


def test_a_review_paused_days_ago_is_not_what_he_is_doing(tmp_path, monkeypatch):
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: None)
    s, asked = Sessions("usaco - Casework review", paused=True), []
    s.status["source"] = "review"
    coach._consider("x", s, NOW, lambda m, **_: asked.append(m) or {"say": ""})
    assert "Casework" not in asked[0] and "nothing running" in asked[0]
