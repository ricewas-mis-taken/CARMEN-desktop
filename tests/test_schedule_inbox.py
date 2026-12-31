from datetime import datetime

import schedule_inbox
from qt_ui.schedule_requests import ScheduleRequests

DAY = datetime(2027, 3, 1)


def entry(ident, what, status="pending", **extra):
    return {"id": ident, "from": "public", "name": "Sam", "what": what, "status": status,
            "date": "2027-03-01", "start": "16:00", "minutes": 30, **extra}


def site(*entries):
    store = {e["id"]: e for e in entries}

    def call(path, body=None):
        if path == "inbox":
            return {"entries": list(store.values())}
        store[body["id"]] = dict(store[body["id"]], status="accepted" if body["accept"] else "declined")
        return {"entry": store[body["id"]]}
    return call, store


def test_claude_screens_and_a_call_always_gets_through(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule_inbox, "CACHE_PATH", str(tmp_path / "e.json"))
    call, store = site(entry("a", "buy my coins"), entry("b", "can we VC"), entry("c", "science fair"))
    asked = []

    def judge(e):
        asked.append(e["id"])
        return e["id"] == "c"

    for _ in range(2):
        schedule_inbox.check(call=call, judge=judge)
    assert asked == ["a", "c"] and store["a"]["status"] == "declined"
    assert [e["id"] for e in schedule_inbox.waiting()] == ["b", "c"]
    assert schedule_inbox.apply([], DAY) == []                        # nothing until he says yes
    schedule_inbox.answer("c", True, call)
    assert [b["title"] for b in schedule_inbox.apply([], DAY)] == ["Appointment: Sam, science fair"]


def test_an_accepted_time_splits_the_work_around_it(monkeypatch, tmp_path):
    import plan_inbox
    monkeypatch.setattr(schedule_inbox, "CACHE_PATH", str(tmp_path / "e.json"))
    call, _ = site(entry("d", "dinner is early", "accepted", **{"from": "family", "type": "dinner"}))
    schedule_inbox.check(call=call)
    work = {"id": "calc", "title": "Calc", "start": DAY.replace(hour=15), "end": DAY.replace(hour=18),
            "todo": "", "sites": [], "apps": []}
    meal = dict(work, id="x", title="Food: dinner", start=DAY.replace(hour=19), end=DAY.replace(hour=20))
    out = schedule_inbox.apply([work, meal], DAY)
    assert [(b["title"], f"{b['start']:%H:%M}", f"{b['end']:%H:%M}") for b in out] == [
        ("Calc", "15:00", "16:00"), ("Dinner", "16:00", "16:30"), ("Calc", "16:30", "18:00")]
    assert plan_inbox.is_rest(out[1]) and schedule_inbox.apply(out, DAY) == out


def test_the_card_shows_a_request_and_sends_the_answer(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(schedule_inbox, "CACHE_PATH", str(tmp_path / "e.json"))
    call, store = site(entry("b", "vc", email="sam@example.com"))
    schedule_inbox.check(call=call)
    monkeypatch.setattr(schedule_inbox, "answer", lambda i, a: call("answer", {"id": i, "accept": a}))
    card = ScheduleRequests()
    qtbot.addWidget(card)
    card.refresh()
    from PySide6.QtWidgets import QPushButton
    assert not card.isHidden()
    assert "sam@example.com" in [b.toolTip() for b in card.findChildren(QPushButton)]
    next(b for b in card.findChildren(QPushButton) if b.text() == "Accept").click()
    qtbot.waitUntil(lambda: store["b"]["status"] == "accepted")
