import json
from datetime import datetime, timedelta

import pytest

import plan_inbox

NOW = datetime(2027, 1, 4, 16, 40)


class FakeSessions:
    def __init__(self, active=False):
        self.active, self.started = active, []

    def get_status(self):
        return {"isActive": self.active}

    def start_session(self, minutes, lock, apps, domains, **extra):
        self.started.append((minutes, lock, apps, domains, extra))
        self.active = True


@pytest.fixture
def folder(tmp_path, monkeypatch):
    pointer = tmp_path / "plan_folder.txt"
    pointer.write_text(str(tmp_path), encoding="utf-8")
    monkeypatch.setattr(plan_inbox, "FOLDER_FILE", str(pointer))
    monkeypatch.setattr(plan_inbox, "STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setattr(plan_inbox, "_pending", {})
    return tmp_path


def write(folder, name, *blocks):
    (folder / name).write_text(json.dumps({"blocks": list(blocks)}), encoding="utf-8")


def block(start="16:30", end="17:20", **extra):
    return {"id": "calc", "title": "Calc", "start": start, "end": end, **extra}


def run(sessions, now=NOW):
    settings = {"last_lock_mode": "hard", "processBlocklist": ["game.exe"], "domainWhitelist": ["a.com"]}
    return plan_inbox.tick(now=now, sessions=sessions, settings=settings)


def test_starts_the_current_block_for_the_time_left(folder):
    write(folder, "plan-2027-01-04-0750.json", block(processBlocklist=[], lock="none"))
    sessions = FakeSessions()
    assert run(sessions) == "Calc"
    minutes, lock, apps, domains, extra = sessions.started[0]
    assert (minutes, lock, apps, domains) == (40, "soft", ["game.exe"], ["a.com"])
    assert extra == {"source": "plan", "event_title": "Calc"}


def test_ending_early_stays_ended(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions = FakeSessions()
    run(sessions)
    sessions.active = False
    assert run(sessions) is None


def test_running_session_wins_and_block_starts_once_free(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions = FakeSessions(active=True)
    assert run(sessions) is None
    sessions.active = False
    assert run(sessions) == "Calc"


def test_newest_plan_for_today_wins(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    write(folder, "plan-2027-01-04-1600.json", block("18:00", "18:50"))
    write(folder, "plan-2027-01-05-0750.json", block())
    assert run(FakeSessions()) is None


@pytest.mark.parametrize("bad", [block("17:20", "16:30"), block("10:00", "17:00"), {"start": "x"}, 5])
def test_bad_blocks_are_ignored(folder, bad):
    write(folder, "plan-2027-01-04-0750.json", bad)
    assert run(FakeSessions()) is None


def test_broken_file_and_missing_setup_do_nothing(folder, monkeypatch):
    (folder / "plan-2027-01-04-0750.json").write_text("{", encoding="utf-8")
    assert run(FakeSessions()) is None
    monkeypatch.setattr(plan_inbox, "FOLDER_FILE", str(folder / "nope.txt"))
    assert run(FakeSessions()) is None


def test_summary_lists_today_without_sites(folder):
    history = [
        {"startTime": "2027-01-04T16:30:00", "endTime": "2027-01-04T17:20:00", "eventTitle": "Calc",
         "endType": "natural", "violationCount": 2, "violationLog": [{"domain": "secret.com"}]},
        {"startTime": "2027-01-03T16:30:00", "endTime": "2027-01-03T17:20:00"},
    ]
    assert plan_inbox.write_summary(now=NOW, history=history)
    text = (folder / "CARMEN 2027-01-04.md").read_text(encoding="utf-8")
    assert "16:30-17:20 Calc: ended natural, 2 slips" in text
    assert "secret" not in text and "01-03" not in text
    assert not plan_inbox.write_summary(now=NOW, history=history)


def prompted(sessions, seconds=0, idle=0, asked=None):
    asked = [] if asked is None else asked
    result = plan_inbox.tick(now=NOW + timedelta(seconds=seconds), sessions=sessions, settings={},
                             ask=lambda *a: asked.append(a), idle_seconds=idle)
    return result, asked


def test_warns_five_minutes_before(folder):
    write(folder, "plan-2027-01-04-0750.json", block("16:44", "17:20"))
    seen = []
    for _ in range(2):
        plan_inbox.tick(now=NOW, sessions=FakeSessions(), notify=lambda t, b: seen.append(t))
    assert seen == ["Coming up"]


def test_asks_first_then_starts_if_ignored(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions = FakeSessions()
    result, asked = prompted(sessions)
    assert result is None and len(asked) == 1 and not sessions.started
    assert prompted(sessions, 60)[0] is None
    assert prompted(sessions, 121)[0] == "Calc"


def test_away_never_starts(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions = FakeSessions()
    prompted(sessions)
    prompted(sessions, 200, idle=700)
    assert not sessions.started
    assert len(prompted(sessions, 220)[1]) == 1     # asks again on return


def test_snooze_and_skip(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions = FakeSessions()
    plan_inbox.answer("calc@16:30", "snooze")
    prompted(sessions)
    assert prompted(sessions, 300) == (None, [])
    assert len(prompted(sessions, 601)[1]) == 1
    plan_inbox.answer("calc@16:30", "skip")
    prompted(sessions, 610)
    assert prompted(sessions, 900) == (None, []) and not sessions.started
    plan_inbox.write_summary(now=NOW, history=[])
    assert "Calc: skipped" in (folder / "CARMEN 2027-01-04.md").read_text(encoding="utf-8")
