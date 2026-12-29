"""The assistant's view of the data: right numbers, nothing private, nothing written."""
import io
import json
import os
import sqlite3
from datetime import date

import pytest

import ai_data
import ai_mcp
import paths

TODAY = date(2026, 12, 24)


@pytest.fixture
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "PRIVATE", str(tmp_path))
    write = lambda name, data: (tmp_path / name).write_text(json.dumps(data))
    write("session_history.json", [{
        "startTime": "2026-12-24T10:00:00", "endTime": "2026-12-24T11:00:00", "source": "task", "eventId": "t1",
        "eventTitle": "Piano", "violationCount": 2, "processBlocklist": ["SECRETAPP"],
        "violationLog": [{"kind": "pause", "timestamp": "2026-12-24T10:20:00"},
                         {"kind": "resume", "timestamp": "2026-12-24T10:30:00"}]}])
    write("tasks.json", {"tasks": [{"id": "t1", "name": "Piano", "targetMinutes": 60, "domainWhitelist": ["SECRET.com"]}]})
    write("config.json", {"apiToken": "SECRETTOKEN"})
    return tmp_path


def test_pauses_do_not_count_and_tasks_get_their_minutes(private):
    assert ai_data.sessions(7, TODAY)["totalMinutes"] == 50
    assert ai_data.tasks(7, TODAY)[0]["minutesByDay"] == {"2026-12-24": 50}


def test_summary_leaves_private_settings_out_and_writes_nothing(private):
    before = sorted(os.listdir(private))
    assert "SECRET" not in ai_data.summary_text(7, TODAY)
    assert sorted(os.listdir(private)) == before


def test_reviews_read_the_database_without_changing_it(private):
    db = sqlite3.connect(private / "calendar.db")
    db.executescript("CREATE TABLE review_topics(id, name); CREATE TABLE review_subjects(id, name);"
                     "CREATE TABLE review_problems(id, topic_id, subject_id, name, stars, review_count,"
                     " next_review_date, fastest_time_seconds, is_deleted, out_of_rotation);"
                     "CREATE TABLE review_sessions(problem_id, started_at, duration_seconds, self_solved, shakiness, is_deleted);"
                     "INSERT INTO review_topics VALUES(1,'Math'); INSERT INTO review_subjects VALUES(1,'Combi');"
                     "INSERT INTO review_problems VALUES(1,1,1,'Pigeonhole',3,0,'2026-12-20',NULL,0,0);")
    db.commit()
    db.close()
    assert [p["name"] for p in ai_data.reviews(30, TODAY)["dueNow"]] == ["Pigeonhole"]


def test_server_speaks_mcp(private):
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
              "params": {"name": "get_focus_sessions", "arguments": {"days": 365}}},
             {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
    out = io.BytesIO()
    ai_mcp.main(io.BytesIO("".join(json.dumps(x) + "\n" for x in lines).encode()), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4]
    assert len(replies[1]["result"]["tools"]) == len(ai_mcp.TOOLS)
    assert replies[2]["result"]["isError"] is False and "error" in replies[3]


def test_reviews_count_toward_their_task_and_split_at_midnight(private):
    (private / "session_history.json").write_text(json.dumps([
        {"startTime": "2026-12-23T23:30:00", "endTime": "2026-12-24T00:30:00", "source": "review", "eventId": "t1"},
        {"startTime": "2026-12-24T09:00:00", "endTime": "2026-12-24T09:30:00", "source": "review", "eventId": "t1",
         "beside": True}]))
    assert ai_data.tasks(7, TODAY)[0]["minutesByDay"] == {"2026-12-23": 30, "2026-12-24": 30}


def test_damaged_files_and_odd_requests_get_an_answer(private):
    (private / "tasks.json").write_text(json.dumps({"tasks": [None, "x", {}]}))
    (private / "screentime.json").write_text(json.dumps({"2026-12-24": None}))
    (private / "plans.json").write_text(json.dumps({"days": {"2026-12-24": None}}))
    (private / "score.json").write_text(json.dumps({"events": None}))
    for name in ai_mcp.TOOLS:
        reply = ai_mcp.handle({"id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": {"days": "lots"}}})
        assert reply["result"]["isError"] is False, name
    assert "error" in ai_mcp.handle({"id": 2, "method": "tools/call", "params": [1]})


def test_everything_has_no_date_or_length_cut(private):
    (private / "session_history.json").write_text(json.dumps([
        {"startTime": f"2020-01-01T{h // 60:02}:{h % 60:02}:00", "endTime": f"2020-01-01T{h // 60:02}:{h % 60:02}:30"}
        for h in range(250)]))
    assert len(ai_data.sessions(365, TODAY)["sessions"]) == 0
    assert len(ai_data.sessions(ai_data.EVERYTHING, TODAY)["sessions"]) == 250
    assert "All history." in ai_data.summary_text(ai_data.EVERYTHING, TODAY)


def test_options_saves_everything_to_the_chosen_file(private, qtbot, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog, QPushButton
    from qt_ui.options_dialog import OptionsDialog
    target = tmp_path / "out.txt"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    dialog = OptionsDialog()
    qtbot.addWidget(dialog)
    button = next(b for b in dialog.findChildren(QPushButton) if b.text().endswith(".txt file"))
    button.click()
    assert "All history." in target.read_text(encoding="utf-8") and button.text() == "Saved"
