"""The weekly strategy, and that everything that talks to him knows it."""
import json
from datetime import datetime, timedelta

import pytest

import coach
import plan_brain
import plan_inbox
import planner_chat
import strategist

NOW = datetime(2027, 1, 3, 17, 30)             # a Sunday


@pytest.fixture(autouse=True)
def brain(tmp_path, monkeypatch, isolate_state):
    folder = tmp_path / "brain"
    folder.mkdir()
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(folder))
    monkeypatch.setattr(plan_brain, "export_board", lambda f: "")
    monkeypatch.setattr(strategist, "_tried", {"at": None})
    return folder


def did(title, day, minutes, **extra):
    start = NOW - timedelta(days=day)
    return {"source": "plan", "eventTitle": title, "startTime": start.isoformat(),
            "endTime": (start + timedelta(minutes=minutes)).isoformat(), "violationLog": [], **extra}


def test_it_is_written_once_a_week_from_sunday_evening_or_the_next_time_the_computer_is_on(brain):
    folder = str(brain)
    assert strategist.due(folder, NOW)
    (brain / "Strategy 2026-12-31.md").write_text("x", encoding="utf-8")
    assert not strategist.due(folder, NOW - timedelta(hours=1)) and strategist.due(folder, NOW)
    assert strategist.due(folder, NOW + timedelta(days=2))
    (brain / "Strategy 2027-01-05.md").write_text("x", encoding="utf-8")
    assert not strategist.due(folder, NOW + timedelta(days=5)) and strategist.due(folder, NOW + timedelta(days=7))


def test_hours_by_goal_come_from_what_he_did_and_what_is_planned(brain):
    (brain / "plan-2027-01-04-0000.json").write_text(json.dumps({"blocks": [
        {"id": "a", "title": "USACO full mock", "start": "10:00", "end": "13:00"},
        {"id": "b", "title": "BREAK", "start": "13:00", "end": "14:00"}]}), encoding="utf-8")
    history = [did("USACO review: Hoofball", 1, 60), did("usaco - Graphs review", 9, 120), did("Something else", 1, 60),
               did("Physics: springs", 2, 30), did("USACO", 1, 60, beside=True)]
    found = strategist.hours(str(brain), NOW, history)
    assert found["USACO"] == {"last 7 days": 1.0, "the 7 before": 2.0, "next 7 days": 3.0} and found["School"]["last 7 days"] == .5
    assert set(found) == {"USACO", "School"}


def test_dodging_is_twice_and_finishing_early_is_not_dodging():
    history = [did("ExploraVision: write", 1, 5, reason="not finished: tired"), did("Finish: ExploraVision: write", 2, 5, reason="nah"),
               did("Calc", 1, 5, reason="done early: all of it"), did("Calc", 2, 5, reason="done early: x"), did("Bio", 1, 5, reason="nah"),
               did("Chem", 1, 5, reason=plan_inbox.MOVED), did("Chem", 1, 5, reason=plan_inbox.MOVED)]
    assert strategist.dodged(NOW, history) == {"ExploraVision: write": 2}


def test_the_week_is_thought_through_and_he_hears_it(brain):
    asked, said = [], []

    def ask(folder, message, resume, session=None):
        asked.append(message)
        if len(asked) == 2:
            (brain / "Strategy 2027-01-03.md").write_text("# Strategy\nWin contest 2.", encoding="utf-8")
        return True, "Contest 2 is\n\nthe week."
    say = lambda who, text: said.append((who, text))
    assert not strategist.tick(NOW, ask, say) and said == []        # it wrote nothing: that is not a strategy
    assert not strategist.tick(NOW + timedelta(minutes=5), ask, say) and len(asked) == 1
    assert strategist.tick(NOW + timedelta(minutes=40), ask, say) and said == [("claude", "Contest 2 is the week.")]
    assert "never today" in asked[0].replace("\n", " ") and not strategist.tick(NOW + timedelta(hours=2), ask, say)


def test_coach_and_chat_both_know_the_strategy(brain, monkeypatch):
    (brain / "Strategy 2027-01-03.md").write_text("Win contest 2.", encoding="utf-8")
    asked = []

    class Idle:
        def get_status(self):
            return {"isActive": False}
    coach._consider("x", Idle(), NOW, lambda m, **_: asked.append(m) or {"say": ""})
    monkeypatch.setattr(plan_brain, "ask_claude", lambda f, m, r, session=None, web=False: asked.append(m) or (True, "ok"))
    planner_chat._put(str(brain), "hi", "")
    assert all("Win contest 2." in m for m in asked) and len(asked) == 2
    assert "one block today that moves him most" in coach._review([], NOW)
