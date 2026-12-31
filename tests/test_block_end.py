import json
from datetime import date, datetime, timedelta

import pytest

import block_end
import coach
import plan_inbox

NOW = datetime(2027, 1, 3, 14, 20)


def at(clock):
    hour, minute = clock.split(":")
    return NOW.replace(hour=int(hour), minute=int(minute))


def block(title, start, end):
    return {"id": title, "title": title, "todo": "", "start": at(start), "end": at(end), "sites": ["x.com"], "apps": []}


def times(blocks):
    return {b["title"]: f"{b['start']:%H:%M}-{b['end']:%H:%M}" for b in blocks}


DAY = [block("Bill", "14:00", "14:50"), block("BREAK", "14:50", "15:10"), block("Hoof", "15:10", "16:00"),
       block("Anki", "16:10", "16:25"), block("Food: dinner", "17:30", "19:00"), block("Packet", "19:00", "19:50")]


def test_the_time_saved_becomes_a_break_nothing_can_be_booked_on():
    new = block_end.break_until_next(DAY, NOW)
    assert times(new)["Bill"] == "14:00-14:20" and times(new)["BREAK (you earned it)"] == "14:20-14:50"
    assert all(plan_inbox.is_rest(b) for b in new if "BREAK" in b["title"])


def test_starting_the_next_thing_moves_work_up_to_the_meal_and_keeps_the_break():
    new, first = block_end.start_next(DAY, NOW)
    assert first["title"] == "Hoof"
    assert times(new) == {"Bill": "14:00-14:20", "Hoof": "14:20-15:10", "BREAK": "15:10-15:30", "Anki": "15:40-15:55",
                          "Food: dinner": "17:30-19:00", "Packet": "19:00-19:50"}


def test_nothing_can_start_when_the_next_thing_is_a_meal():
    assert block_end.start_next(DAY[:1] + DAY[4:], NOW) is None


def test_ten_more_minutes_push_what_follows_and_not_the_meal():
    new, more = block_end.keep_going(DAY[0], DAY, 40, at("14:50"))
    assert (more["title"], more["sites"], times([more])["Bill"]) == ("Bill", ["x.com"], "14:50-15:30")
    after = {b["title"]: f"{b['start']:%H:%M}" for b in new if b["id"] in ("BREAK", "Hoof", "Food: dinner")}
    assert after == {"BREAK": "15:30", "Hoof": "15:50", "Food: dinner": "17:30"}


def test_a_day_off_starts_nothing(tmp_path, monkeypatch):
    import breaks
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(breaks, "on_break", lambda day: day == NOW.date())
    (tmp_path / "plan-2027-01-03-0000.json").write_text(json.dumps({"blocks": [
        {"id": "a", "title": "Calc", "start": "14:00", "end": "14:50"}]}), encoding="utf-8")
    assert plan_inbox.tick(now=NOW, sessions=object(), settings={}) is None


def test_a_block_that_went_by_is_noticed_but_not_one_he_worked_on(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(plan_inbox, "STATE_PATH", str(tmp_path / "state.json"))
    (tmp_path / "plan-2027-01-03-0000.json").write_text(json.dumps({"blocks": [
        {"id": "a", "title": "Calc", "start": "10:00", "end": "10:50"}, {"id": "b", "title": "Physics", "start": "11:00", "end": "11:50"},
        {"id": "l", "title": "Food: lunch", "start": "12:00", "end": "13:00"},
        {"id": "c", "title": "Later", "start": "15:00", "end": "15:50"}]}), encoding="utf-8")
    found = coach.missed({"isActive": False}, [{"eventTitle": "Calc"}], NOW)
    assert len(found) == 1 and "Physics" in found[0][1]


def test_a_finished_review_block_comes_off_the_review_list(isolate_review_db):
    import review_store
    topic = review_store.create_topic("USACO")
    subject = review_store.create_subject(topic["id"], "Graphs", "#4A90D9")
    p = review_store.create_problem(topic["id"], subject["id"], "The Great Revegetation", 3, "text", description_text="x")
    conn = review_store._get_conn()
    conn.execute("UPDATE review_problems SET next_review_date = ? WHERE id = ?", (date.today().isoformat(), p["id"]))
    conn.commit()
    found = block_end.review_problem("USACO review: Great Revegetation")
    assert found["id"] == p["id"] and block_end.review_problem("USACO full mock") is None
    end = datetime.now()
    block_end.log_review(found, {"startTime": (end - timedelta(minutes=30)).isoformat(), "endTime": end.isoformat(),
                                 "violationLog": []}, True)
    assert review_store.list_sessions(p["id"])[0]["durationSeconds"] == 1800
    assert block_end.review_problem("USACO review: Great Revegetation") is None


@pytest.fixture
def card(qtbot, monkeypatch):
    from qt_ui import finish_card
    calls = {"ended": [], "saved": []}
    status = {"isActive": True, "source": "plan", "eventTitle": "Bill"}
    monkeypatch.setattr(finish_card.session_manager, "get_status", lambda: status)
    monkeypatch.setattr(finish_card.session_manager, "end_session", lambda end_type, reason: calls["ended"].append(reason))
    monkeypatch.setattr(block_end, "review_problem", lambda title: None)
    now = datetime.now().replace(hour=14, minute=20)
    shift = now - NOW
    monkeypatch.setattr(block_end, "today", lambda now=None: [
        {**b, "start": b["start"] + shift, "end": b["end"] + shift} for b in DAY])

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(finish_card, "datetime", Clock)
    monkeypatch.setattr(block_end, "save", lambda blocks, now, begin=None: calls["saved"].append((times(blocks), begin)))
    window = finish_card.FinishCard("Bill")
    qtbot.addWidget(window)
    return window, calls


def test_done_early_from_the_card(card):
    window, calls = card
    window.ask_end()
    window.buttons["I'm done"].click()
    window.entry.returnPressed.emit()                  # nothing typed: nothing happens
    assert calls["ended"] == []
    window.entry.setText("solved it")
    window.entry.returnPressed.emit()
    assert calls["ended"] == ["done early: solved it"] and "Start Hoof now" in window.buttons
    window.buttons["Take the break"].click()
    assert "BREAK (you earned it)" in calls["saved"][0][0]


def test_stopping_and_running_out_of_time_from_the_card(card):
    window, calls = card
    window.ask_end()
    window.buttons["Stop, not done"].click()
    window.entry.setText("part b")
    window.entry.returnPressed.emit()
    assert calls["ended"] == ["not finished: part b"]
    window.ask_over()
    window.buttons["10 more min"].click()
    assert calls["saved"][0][1]["title"] == "Bill"


def test_an_accepted_appointment_is_never_moved_or_jumped():
    day = DAY[:3] + [block("Appointment: dentist", "16:00", "16:10")] + DAY[3:]
    new, _first = block_end.start_next(day, NOW)
    assert times(new)["Appointment: dentist"] == "16:00-16:10" and times(new)["Anki"] == "16:10-16:25"
