from datetime import datetime

import schedule_inbox
from PySide6.QtWidgets import QPushButton

from qt_ui.notifications_tab import NotificationsTab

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
    assert asked == ["a", "b", "c"] and store["a"]["status"] == "declined"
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


def click(tab, text):
    next(b for b in tab.findChildren(QPushButton) if b.text() == text and not b.parent().parent() is None).click()


def test_a_request_can_be_moved_cancelled_and_cleared(qtbot, monkeypatch, tmp_path):
    monkeypatch.setattr(schedule_inbox, "CACHE_PATH", str(tmp_path / "e.json"))
    call, store = site(entry("b", "vc", email="sam@example.com"))
    schedule_inbox.check(call=call)
    real, sent = schedule_inbox.answer, []

    def answer(i, accept, change=None):
        sent.append((accept, change))
        return real(i, accept, call, change)

    monkeypatch.setattr(schedule_inbox, "answer", answer)
    tab = NotificationsTab()
    qtbot.addWidget(tab)
    assert "sam@example.com" in [b.toolTip() for b in tab.findChildren(QPushButton)]
    click(tab, "Save new time")
    qtbot.waitUntil(lambda: store["b"]["status"] == "accepted")
    assert sent[0] == (True, {"date": "2027-03-01", "start": "16:00", "minutes": 30})
    qtbot.waitUntil(lambda: schedule_inbox.waiting() == [])
    tab.views.button(1).click()
    qtbot.waitUntil(lambda: any(b.text() == "Delete" for b in tab.findChildren(QPushButton)))
    click(tab, "Delete")
    qtbot.waitUntil(lambda: store["b"]["status"] == "declined")
    qtbot.waitUntil(lambda: schedule_inbox.answered("accepted") == [])
    assert schedule_inbox.answered("declined") == []


def work(title, start, end, **extra):
    return {"id": title, "title": title, "todo": "", "start": start, "end": end, "sites": [], "apps": [], **extra}


def accepted(what, begin, minutes=60, **placed):
    e = entry("v", what, "accepted", date=f"{begin:%Y-%m-%d}", start=f"{begin:%H:%M}", minutes=minutes, email="s@x.com")
    call, store = site(e)
    schedule_inbox.check(call=call, judge=lambda _e: {"let_in": True, **placed})
    return call, store


def test_a_vc_for_fun_leaves_the_plan_alone_and_is_shown_beside_it():
    accepted("vc for fun", DAY.replace(hour=16), beside=True, where="discord")
    plan = [work("Calc", DAY.replace(hour=15), DAY.replace(hour=18))]
    assert schedule_inbox.apply(plan, DAY) == plan
    assert [b["title"] for b in schedule_inbox.beside(DAY)] == ["Appointment: Sam, vc for fun"]
    assert "beside his work" in schedule_inbox.lines(DAY)[0]


def test_an_unread_vc_never_takes_time_from_work():
    call, _ = site(entry("v", "want to vc", "accepted"))
    schedule_inbox.check(call=call, judge=lambda e: None)               # Claude is away
    plan = [work("Calc", DAY.replace(hour=15), DAY.replace(hour=18))]
    assert schedule_inbox.apply(plan, DAY) == plan and len(schedule_inbox.beside(DAY)) == 1


def test_discord_is_open_only_while_the_call_runs():
    accepted("vc", DAY.replace(hour=16), beside=True, where="discord")

    class Sessions:
        status = {"isActive": True, "startTime": "s", "processBlocklist": ["Steam.exe", "Discord.exe"], "domainWhitelist": ["usaco.org"]}

        def get_status(self):
            return dict(self.status)

        def update_blocklist(self, apps, sites):
            self.status.update(processBlocklist=apps, domainWhitelist=sites)
    s = Sessions()
    schedule_inbox.allow_calls(s, DAY.replace(hour=15, minute=59))
    assert "Discord.exe" in s.status["processBlocklist"]
    for _ in range(2):
        schedule_inbox.allow_calls(s, DAY.replace(hour=16, minute=5))
    assert s.status["processBlocklist"] == ["Steam.exe"] and s.status["domainWhitelist"] == ["usaco.org", "discord.com"]
    schedule_inbox.allow_calls(s, DAY.replace(hour=17))
    assert sorted(s.status["processBlocklist"]) == ["Discord.exe", "Steam.exe"] and s.status["domainWhitelist"] == ["usaco.org"]


def test_work_under_an_appointment_gets_a_new_place_and_comes_back_when_it_is_deleted(monkeypatch):
    plan = [work("Calc", DAY.replace(hour=15), DAY.replace(hour=17)), work("Food: dinner", DAY.replace(hour=17), DAY.replace(hour=18))]
    monkeypatch.setattr(schedule_inbox, "_planned", lambda day: plan)
    call, _ = site(entry("i", "mock interview", minutes=90))
    schedule_inbox.check(call=call, judge=lambda e: {"let_in": True, "beside": False})
    schedule_inbox.answer("i", True, call)
    said = []
    assert not schedule_inbox.replan(lambda what: said.append(what))                 # Claude is away: kept for later
    assert schedule_inbox.replan(lambda what: said.append(what) or True)
    assert '"Calc"' in said[1] and '"minutes lost": 60' in said[1] and "dinner" not in said[1]
    baked = schedule_inbox.apply(plan, DAY)
    assert [b["title"] for b in baked if b["title"].startswith("App")]
    schedule_inbox.answer("i", False, call)
    assert not [b for b in schedule_inbox.apply(baked, DAY) if b["title"].startswith("App")]
    schedule_inbox.replan(lambda what: said.append(what) or True)
    assert "deleted" in said[2] and schedule_inbox._cache()["todo"] == []


def test_claude_offers_a_better_time_and_one_press_takes_it(qtbot, monkeypatch):
    call, store = site(entry("b", "talk about the project"))
    schedule_inbox.check(call=call, judge=lambda e: {"let_in": True, "beside": False, "date": "2027-03-01", "start": "20:30",
                                                     "why": "It lands on your mock."})
    sent = []
    monkeypatch.setattr(schedule_inbox, "answer", lambda i, accept, change=None: sent.append((accept, change)))
    tab = NotificationsTab()
    qtbot.addWidget(tab)
    click(tab, "Accept, but Mon 8:30 PM")
    qtbot.waitUntil(lambda: sent == [(True, {"date": "2027-03-01", "start": "20:30", "minutes": 30})])


def test_it_can_be_deleted_from_today_and_from_the_chat(qtbot, isolate_review_db, isolate_state, isolate_config, monkeypatch, tmp_path):
    import plan_actions
    from PySide6.QtWidgets import QMessageBox
    from qt_ui import plan_tab
    begin = datetime.now().replace(hour=23, minute=0, second=0, microsecond=0)
    call, store = accepted("vc for fun", begin, 30, beside=True)
    real = schedule_inbox.answer
    monkeypatch.setattr(schedule_inbox, "answer", lambda i, ok, change=None: real(i, ok, call, change))
    monkeypatch.setattr(plan_tab.plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(plan_tab.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    tab = plan_tab.PlanTab()
    qtbot.addWidget(tab)
    tab.timeline.open_detail("fam-v")
    assert not tab.timeline.detail_remove.isHidden() and tab.timeline.detail_allow.isHidden()
    tab.timeline.detail_remove.click()
    qtbot.waitUntil(lambda: store["v"]["status"] == "declined")
    qtbot.waitUntil(lambda: not [b for b in tab.timeline._blocks if b["id"] == "fam-v"])
    store["v"]["status"] = "accepted"
    schedule_inbox.check(call=call, judge=lambda e: None)
    schedule_inbox._write({**schedule_inbox._cache(), "cleared": []})
    asked = []
    out = plan_actions.execute([{"do": "delete_appointment", "name": "vc for fun"}], confirm=lambda q: asked.append(q) or True)
    assert out == ["Deleted Appointment: Sam, vc for fun"] and "email" in asked[0]


def test_the_details_of_a_long_block_open_where_it_was_pressed(qtbot):
    from PySide6.QtCore import QPoint, Qt
    from qt_ui.day_timeline import DayTimeline
    view = DayTimeline()
    qtbot.addWidget(view)
    view.now = DAY.replace(hour=14)
    view.resize(600, 1600)
    view.set_blocks([work("fam-v", DAY.replace(hour=14), DAY.replace(hour=20))])
    with qtbot.waitSignal(view.opened):
        qtbot.mouseClick(view, Qt.LeftButton, pos=QPoint(200, 60))
    assert view.detail.y() <= 80 and not view.detail_remove.isHidden()
