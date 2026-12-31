import pytest

import plan_task
import tasks_store

TASKS = [{"id": "u", "name": "usaco"}, {"id": "c", "name": "Chinese"}, {"id": "s", "name": "School"}]


@pytest.mark.parametrize("title, sites, task", [
    ("USACO review: Hoofball", [], "u"), ("USACO CONTEST 1 (hours 1-3)", [], "u"), ("Chinese Anki", [], "c"),
    ("Chinese: weekly homework + Anki", [], "c"), ("Physics: work and energy", [], "s"), ("Calc Bonus #11", [], "s"),
    ("Romeo and Juliet: run lines", [], "s"), ("Redo everything", ["myap.collegeboard.org"], "s"),
    ("Make-up: Physics Final Review Packet", [], "s"), ("TypeSense: email Rose", ["mail.google.com"], None),
    ("ExploraVision: team call", [], None), ("COSMOS: final essay", [], None), ("Food: lunch", [], None)])
def test_which_task_a_block_counts_toward(title, sites, task):
    assert plan_task.match(title, TASKS, sites) == task


def test_no_school_task_or_an_archived_one_counts_nowhere():
    assert plan_task.match("Physics", TASKS[:2]) is None
    assert plan_task.match("USACO mock", [{"id": "u", "name": "usaco", "archived": True}]) is None


def test_planned_time_fills_the_goal(monkeypatch):
    from datetime import date
    monkeypatch.setattr(tasks_store, "load_tasks", lambda *a, **k: TASKS)
    row = {"source": "plan", "startTime": "2026-12-31T11:40:00", "endTime": "2026-12-31T12:25:00", "violationLog": []}
    sessions = [{**row, "eventTitle": "Physics final: gravitation + springs"},                 # from before
                {**row, "eventTitle": "Redo it", "eventId": "s"}, {**row, "eventTitle": "TypeSense: email Rose"}]
    day = date(2026, 12, 31)
    assert tasks_store.logged_seconds_for_date(TASKS[2], day, sessions) == 90 * 60
    assert tasks_store.logged_seconds_for_date(TASKS[0], day, sessions) == 0
