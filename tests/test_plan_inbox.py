import json
from datetime import datetime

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
    return tmp_path


def write(folder, name, *blocks):
    (folder / name).write_text(json.dumps({"blocks": list(blocks)}), encoding="utf-8")


def block(start="16:30", end="17:20", **extra):
    return {"id": "calc", "title": "Calc", "start": start, "end": end, **extra}


def run(sessions, now=NOW):
    settings = {"last_lock_mode": "soft", "processBlocklist": ["game.exe"], "domainWhitelist": ["a.com"]}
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
