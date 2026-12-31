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
    monkeypatch.setattr(plan_inbox, "_warned", {})
    return tmp_path


def write(folder, name, *blocks):
    (folder / name).write_text(json.dumps({"blocks": list(blocks)}), encoding="utf-8")


def block(start="16:30", end="17:20", **extra):
    return {"id": "calc", "title": "Calc", "start": start, "end": end, **extra}


def run(sessions, now=NOW):
    settings = {"last_lock_mode": "hard", "processBlocklist": ["game.exe"], "domainWhitelist": ["a.com"]}
    return plan_inbox.tick(now=now, sessions=sessions, settings=settings)


def test_hard_lock_with_saved_lists_plus_the_block_s_allowances(folder):
    write(folder, "plan-2027-01-04-0750.json", block(sites=["b.com"], apps=["Game.exe"], todo="Bonus 11"))
    sessions, popups = FakeSessions(), []
    settings = {"processBlocklist": ["game.exe", "chat.exe"], "domainWhitelist": ["a.com"]}
    assert plan_inbox.tick(now=NOW, sessions=sessions, settings=settings,
                           popup=lambda *a: popups.append(a)) == "Calc"
    minutes, lock, apps, domains, extra = sessions.started[0]
    assert (minutes, lock, apps, domains) == (40, "hard", ["chat.exe"], ["a.com", "b.com"])
    assert "Bonus 11" in popups[0][1]


def test_four_warnings_once_each(folder):
    write(folder, "plan-2027-01-04-0750.json", block("16:45", "17:20"))
    seen = []
    for before in (400, 299, 298, 60, 30, 15, 14):
        plan_inbox.tick(now=NOW.replace(minute=45) - timedelta(seconds=before), sessions=FakeSessions(),
                        notify=lambda title, body: seen.append(title.split(" in ")[1]))
    assert seen == ["5 minutes", "1 minute", "30 seconds", "15 seconds"]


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


def test_paused_session_does_not_hold_back_a_block(folder, monkeypatch):
    class Paused(FakeSessions):
        def get_status(self):
            return {"isActive": True, "isPaused": True}

    write(folder, "plan-2027-01-04-0750.json", block())
    assert run(Paused()) == "Calc"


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
