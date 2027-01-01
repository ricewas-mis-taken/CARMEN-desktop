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
    sessions = FakeSessions()
    settings = {"processBlocklist": ["game.exe", "chat.exe"], "domainWhitelist": ["a.com"]}
    assert plan_inbox.tick(now=NOW, sessions=sessions, settings=settings) == "Calc"
    minutes, lock, apps, domains, extra = sessions.started[0]
    assert (minutes, lock, apps, domains) == (40, "hard", ["chat.exe"], ["a.com", "b.com", "claude.ai"])
    assert plan_inbox.current_task("Calc", NOW) == "Bonus 11"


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


def asked_tick(sessions, asks, now):
    return plan_inbox.tick(now=now, sessions=sessions, settings={}, ask=lambda *a: asks.append(a))


@pytest.fixture(autouse=True)
def fresh_answers(monkeypatch):
    monkeypatch.setattr(plan_inbox, "_asked", {})
    monkeypatch.setattr(plan_inbox, "_go", set())


def test_asks_first_starts_on_yes_or_after_no_answer(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions, asks = FakeSessions(), []
    assert asked_tick(sessions, asks, NOW) is None and len(asks) == 1
    assert asked_tick(sessions, asks, NOW + timedelta(seconds=179)) is None and len(asks) == 1
    assert asked_tick(sessions, asks, NOW + timedelta(seconds=181)) == "Calc"


def test_start_now(folder):
    write(folder, "plan-2027-01-04-0750.json", block())
    sessions, asks = FakeSessions(), []
    asked_tick(sessions, asks, NOW)
    plan_inbox.answer(asks[0][0], "start", now=NOW)
    assert asked_tick(sessions, asks, NOW) == "Calc"


def test_snoozes_twice_then_puts_off_once_with_a_reason(folder):
    write(folder, "plan-2027-01-04-0750.json", block("16:40", "18:00"))
    sessions, asks, now = FakeSessions(), [], NOW
    for left in (2, 1):
        asked_tick(sessions, asks, now)
        assert asks[-1][2] == left
        plan_inbox.answer(asks[-1][0], "snooze", now=now)
        assert asked_tick(sessions, asks, now + timedelta(minutes=4)) is None
        now += timedelta(minutes=5, seconds=1)
    asked_tick(sessions, asks, now)
    assert asks[-1][2:] == (0, True)
    plan_inbox.answer(asks[-1][0], "later", "  ", now=now)        # no reason, no delay
    plan_inbox.answer(asks[-1][0], "later", "dinner", now=now)
    now += timedelta(minutes=30, seconds=1)
    count = len(asks)
    asked_tick(sessions, asks, now)
    assert len(asks) == count + 1 and asks[-1][2:] == (0, False) and not sessions.started
    plan_inbox.write_summary(now=now, history=[])
    assert "dinner" in (folder / "CARMEN 2027-01-04.md").read_text(encoding="utf-8")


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


def test_meals_and_breaks_never_lock(folder):
    write(folder, "plan-2027-01-04-0750.json", block(title="Food: lunch"))
    assert run(FakeSessions()) is None
    write(folder, "plan-2027-01-04-0751.json", block(title="BREAK"), block(title="Breakdown of energy"))
    assert run(FakeSessions()) == "Breakdown of energy"


def test_a_day_with_sixteen_blocks_keeps_the_last_ones(folder):
    write(folder, "plan-2027-01-04-0750.json",
          *[block(f"{6 + i:02d}:00", f"{6 + i:02d}:30", id=str(i), title=f"b{i}") for i in range(16)])
    assert plan_inbox.load_blocks(str(folder), NOW)[-1]["title"] == "b15"


def test_a_plan_made_ahead_loads_that_day_and_loses_to_one_made_that_morning(folder):
    write(folder, "plan-2027-01-05-0000.json", block(title="Ahead"))
    tomorrow = NOW + timedelta(days=1)
    assert [b["title"] for b in plan_inbox.load_blocks(str(folder), NOW)] == []
    assert plan_inbox.load_blocks(str(folder), tomorrow)[0]["title"] == "Ahead"
    write(folder, "plan-2027-01-05-0750.json", block(title="That morning"))
    assert plan_inbox.load_blocks(str(folder), tomorrow)[0]["title"] == "That morning"


def _times(blocks):
    return [(b["title"], f"{b['start']:%H:%M}-{b['end']:%H:%M}") for b in blocks]


def test_a_plan_that_forgot_lunch_gets_one_and_the_gap_absorbs_the_move(folder):
    write(folder, "plan-2027-01-04-0750.json", block("11:30", "12:25", title="a", id="a"),
          block("12:40", "13:20", title="b", id="b"), block("13:25", "14:15", title="c", id="c"),
          block("16:00", "16:30", title="d", id="d"))
    assert _times(plan_inbox.load_blocks(str(folder), NOW)) == [
        ("a", "11:30-12:25"), ("Food: lunch", "12:25-13:10"), ("b", "13:10-13:50"), ("c", "13:50-14:40"),
        ("d", "16:00-16:30")]


def test_a_day_with_its_own_meals_or_after_school_is_left_alone(folder):
    write(folder, "plan-2027-01-04-0750.json", block("10:00", "14:30", title="x"), block("10:30", "13:30", title="mock", id="1"),
          block("13:30", "14:30", title="last hour", id="2"), block("14:30", "15:15", title="Food: lunch", id="3"))
    assert _times(plan_inbox.load_blocks(str(folder), NOW))[-1] == ("Food: lunch", "14:30-15:15")
    write(folder, "plan-2027-01-04-0751.json", block("19:00", "19:50", title="evening"))
    assert _times(plan_inbox.load_blocks(str(folder), NOW)) == [("evening", "19:00-19:50")]


def test_a_block_of_a_task_runs_on_the_lists_of_that_task(folder, monkeypatch):
    import plan_task
    tasks = {"u": {"id": "u", "name": "USACO", "processBlocklist": ["chat.exe"], "domainWhitelist": ["usaco.org", "usaco.guide"], "browserProfileBlocklist": ["p1"]},
             "e": {"id": "e", "name": "Essay"}}
    monkeypatch.setattr("tasks_store.load_tasks", lambda *a, **k: list(tasks.values()))
    monkeypatch.setattr("tasks_store.get_task", tasks.get)

    def started(title):
        for old in folder.glob("plan-*"):
            old.unlink()
        write(folder, "plan-2027-01-04-0750.json", {**block(sites=["tiktok.com"], apps=["chat.exe"]), "title": title, "id": title})
        sessions = FakeSessions()
        plan_inbox.tick(now=NOW, sessions=sessions, settings={"processBlocklist": ["game.exe", "chat.exe"], "domainWhitelist": ["a.com"]})
        _, _, apps, sites, extra = sessions.started[0]
        return apps, sites, extra["event_id"], extra.get("blocked_browser_profiles")
    assert started("USACO review: Hoofball") == (["chat.exe"], ["usaco.org", "usaco.guide"], "u", ["p1"])
    assert started("USACO full mock") == (["chat.exe"], ["usaco.org"], "u", ["p1"])                   # contest rules still hold
    assert started("Essay draft") == (["game.exe"], ["a.com", "tiktok.com", "claude.ai"], "e", None)  # nothing was ever picked for it
    assert started("TypeSense") == (["game.exe"], ["a.com", "tiktok.com", "claude.ai"], None, None)
    assert plan_task.rules("gone") is None
