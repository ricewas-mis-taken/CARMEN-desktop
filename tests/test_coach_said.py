"""Scheduled tasks tell him things in Carmen, short, instead of in a long chat."""
import json
from datetime import datetime, timedelta

import coach
import plan_inbox

NOW = datetime(2027, 1, 4, 16, 20)


def test_it_is_said_once_short_and_only_when_it_is_still_about_today(tmp_path, monkeypatch):
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    put = lambda name, what: (tmp_path / name).write_text(what, encoding="utf-8")
    put("say-2027-01-04-1615.json", json.dumps({"say": "Calc is 14 problems.\n\nStart now."}))
    put("say-2027-01-04-0750.json", json.dumps({"say": "old"}))
    put("say-2027-01-04-1616.json", '{"say": "half')
    coach.read_said(NOW)
    coach.read_said(NOW)
    assert [(m["text"], m.get("done")) for m in coach.thread()] == [("Calc is 14 problems. Start now.", True)]
    put("say-2027-01-04-1616.json", json.dumps({"say": "word " * 200}))
    put("say-2027-01-04-1617.json", json.dumps({"say": "How was school?"}))
    coach.read_said(NOW + timedelta(minutes=1))
    long, asks = coach.thread()[1:]
    assert len(long["text"]) <= coach.SAY_LENGTH + 1 and long["text"].endswith("…")
    assert asks["text"] == "How was school?" and "done" not in asks
