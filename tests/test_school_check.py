"""The first time he is at the computer after school, Carmen looks at Canvas itself and fits the homework into the day."""
from datetime import datetime, timedelta

import pytest

import browse
import coach
import plan_inbox
import school_check

MONDAY = datetime(2027, 1, 4, 16, 20)


class Sessions:
    def __init__(self, status=None):
        self.status = status or {"isActive": False}
        self.lists = []

    def get_status(self):
        return dict(self.status)

    def update_blocklist(self, processes, domains):
        self.lists.append(list(domains))
        self.status["domainWhitelist"] = list(domains)


@pytest.fixture
def calls(monkeypatch, tmp_path):
    monkeypatch.setattr(school_check, "STATE_PATH", str(tmp_path / "school_check.json"))
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(coach, "_claude", lambda: "claude")
    made = {"browse": [], "said": [], "fit": []}

    def start(task, notes="", say=None, failed=None, **_):
        made["browse"].append((task, say, failed))
    monkeypatch.setattr(browse, "start", start)
    monkeypatch.setattr(coach, "say", lambda who, text, *a, **k: made["said"].append(text))
    monkeypatch.setattr(coach, "_consider", lambda what, *a, **k: made["fit"].append(what))
    monkeypatch.setattr(school_check.memory, "brief", lambda folder: "")
    return made


def test_it_waits_for_after_school_a_weekday_and_him(calls):
    s = Sessions()
    school_check.tick(MONDAY.replace(hour=14, minute=59), 0, s)
    school_check.tick(MONDAY - timedelta(days=2), 0, s)          # a Saturday
    school_check.tick(MONDAY, 900, s)                            # the PC is on but he isn't there
    assert not calls["browse"]
    school_check.tick(MONDAY, 0, s)
    assert len(calls["browse"]) == 1


def test_one_answer_a_day_is_said_and_fitted_into_the_plan(calls):
    s = Sessions()
    school_check.tick(MONDAY, 0, s)
    calls["browse"][0][1]("Calc: 14 problems.")
    assert calls["said"] == ["Calc: 14 problems."] and "14 problems" in calls["fit"][0]
    school_check.tick(MONDAY + timedelta(hours=1), 0, s)
    assert len(calls["browse"]) == 1
    school_check.tick(MONDAY + timedelta(days=1), 0, s)
    assert len(calls["browse"]) == 2


def test_a_failed_look_is_tried_again_quietly_then_said_once(calls):
    s = Sessions()
    for n in range(5):
        now = MONDAY + timedelta(minutes=11 * n)
        school_check.tick(now, 0, s)
        school_check.tick(now + timedelta(minutes=1), 0, s)      # not again straight away
        if len(calls["browse"]) == n + 1:
            calls["browse"][n][2]("Chrome was not open.")
    assert len(calls["browse"]) == school_check.TRIES
    assert len(calls["said"]) == 1 and "Chrome was not open." in calls["said"][0] and not calls["fit"]


def test_a_browser_that_is_busy_does_not_use_up_a_try(calls, monkeypatch):
    def busy(*a, **k):
        raise ValueError("I'm still browsing for the last thing")
    real = browse.start
    monkeypatch.setattr(browse, "start", busy)
    for n in range(5):
        school_check.tick(MONDAY + timedelta(minutes=n), 0, Sessions())
    monkeypatch.setattr(browse, "start", real)
    school_check.tick(MONDAY + timedelta(minutes=6), 0, Sessions())
    assert len(calls["browse"]) == 1


def test_a_running_block_lets_canvas_through_only_while_it_looks(calls):
    s = Sessions({"isActive": True, "processBlocklist": [], "domainWhitelist": ["desmos.com"]})
    school_check.tick(MONDAY, 0, s)
    assert s.status["domainWhitelist"] == ["desmos.com", "instructure.com"]
    calls["browse"][0][1]("Nothing new.")
    assert s.status["domainWhitelist"] == ["desmos.com"]


def test_stop_means_not_again_today(calls):
    s = Sessions()
    school_check.tick(MONDAY, 0, s)
    calls["browse"][0][2](browse.STOPPED)
    school_check.tick(MONDAY + timedelta(hours=1), 0, s)
    assert len(calls["browse"]) == 1 and not calls["said"]
