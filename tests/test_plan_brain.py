import types
from datetime import datetime

import plan_brain

NOW = datetime(2027, 1, 4, 16, 40)


def test_saved_plan_reads_back(tmp_path):
    block = {"id": "a", "title": "Calc", "todo": "Bonus", "sites": ["a.com"], "apps": [],
             "start": NOW.replace(hour=17), "end": NOW.replace(hour=18)}
    plan_brain.save_plan(str(tmp_path), [block], now=NOW)
    assert plan_brain.current_blocks(str(tmp_path), now=NOW) == [block]


def test_board_text():
    text = plan_brain.board_text([{"name": "Essay", "importance": 8}],
                                 [{"name": "Anki", "targetMinutes": 15}], ["call", " "])
    assert "[8] Essay" in text and "Anki: 15 min" in text and "- call" in text


def test_chat_has_only_file_tools(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(plan_brain.shutil, "which", lambda name: "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")

    def run(command, **kw):
        seen.update(command=command, **kw)
        return types.SimpleNamespace(returncode=0, stdout="ok\n", stderr="")

    assert plan_brain.ask_claude(str(tmp_path), "hi", False, run=run) == (True, "ok")
    assert seen["cwd"] == str(tmp_path) and seen["input"].endswith("hi") and "planner" in seen["input"]
    assert seen["command"][seen["command"].index("--tools") + 1] == "Read,Glob,Grep,Write"
    assert "--continue" not in seen["command"]
    assert "ANTHROPIC_API_KEY" not in seen["env"]


def test_the_board_exports_for_the_chat(isolate_review_db, isolate_state, isolate_config, tmp_path):
    import plan_brain
    plan_brain.export_board(str(tmp_path))
    assert (tmp_path / plan_brain.BOARD_FILE).read_text(encoding="utf-8").startswith("# CARMEN board")


def test_the_parents_get_times_and_names_only_and_only_when_they_change(monkeypatch):
    from datetime import datetime, timedelta
    import plan_inbox, schedule_inbox
    now = datetime(2027, 1, 1, 12)
    block = {"title": "Physics", "todo": "secret", "start": now, "end": now + timedelta(minutes=50)}
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: "f")
    monkeypatch.setattr(plan_inbox, "load_blocks", lambda folder, day: [block] if day.date() == now.date() else [])
    monkeypatch.setattr(schedule_inbox, "_published", {"days": None})
    sent = []
    assert schedule_inbox.publish(lambda path, body: sent.append((path, body)), now) and not schedule_inbox.publish(lambda *a: 1 / 0, now)
    assert sent == [("plan", {"days": {"2027-01-01": [{"s": "12:00", "e": "12:50", "t": "Physics"}]}})]
