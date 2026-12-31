import json
from datetime import datetime, timedelta

import pytest

import coach
import plan_inbox

NOW = datetime(2027, 1, 4, 19, 20)
STATUS = {"isActive": True, "isPaused": False, "isBreak": False, "sessionId": "s1", "source": "plan",
          "eventTitle": "Physics packet", "startTime": "2027-01-04T19:00:00", "endTime": "2027-01-04T19:50:00",
          "processBlocklist": [], "domainWhitelist": ["youtube.com"], "domainWhitelistAdditions": [], "violationLog": []}


class Sessions:
    def __init__(self, **extra):
        self.status, self.end = {**STATUS, **extra}, None

    def get_status(self):
        return self.status

    def update_blocklist(self, apps, domains):
        self.status["domainWhitelist"] = domains

    def set_end(self, end):
        self.end = end


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "private" / "coach.json"))
    monkeypatch.setattr(coach, "_listeners", [])
    folder = tmp_path / "brain"
    folder.mkdir()
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(folder))
    return folder


def at(clock):
    hour, minute = clock.split(":")
    return NOW.replace(hour=int(hour), minute=int(minute))


def block(id_, start, end):
    return {"id": id_, "title": id_, "todo": "", "start": at(start), "end": at(end), "sites": [], "apps": []}


def times(blocks):
    return {b["id"]: f"{b['start']:%H:%M}-{b['end']:%H:%M}" for b in blocks}


DAY = [block("packet", "19:00", "19:50"), block("misses", "20:00", "20:50"), block("lines", "22:00", "22:20")]


def test_making_a_block_longer_only_pushes_what_it_runs_into():
    new = coach.change_plan(DAY, [{"do": "resize", "id": "packet", "minutes": 70}], NOW, "packet")
    assert times(new) == {"packet": "19:00-20:10", "misses": "20:20-21:10", "lines": "22:00-22:20"}


def test_shorter_now_and_the_rest_later():
    new = coach.change_plan(DAY, [{"do": "resize", "id": "packet", "minutes": 25},
                                  {"do": "add", "title": "Packet, the rest", "start": "21:00", "minutes": 25}], NOW)
    assert times(new)["packet"] == "19:00-19:25"
    assert [b["title"] for b in new if b["start"] == at("21:00")] == ["Packet, the rest"]


@pytest.mark.parametrize("change", [
    {"do": "resize", "id": "lines", "minutes": 120},           # past the end of the day
    {"do": "resize", "id": "nope", "minutes": 20}, {"do": "resize", "id": "packet", "minutes": 500},
    {"do": "resize", "id": "misses", "minutes": -5}, {"do": "move", "id": "packet", "start": "21:00"},
    {"do": "delete", "id": "misses"}, {"do": "move", "id": "misses", "start": "late"}, "nonsense"])
def test_a_change_that_makes_no_sense_changes_nothing(change):
    assert coach.change_plan(DAY, [change], NOW, "packet") is None


def test_everything_he_submits_is_read_once():
    status = {**STATUS, "domainWhitelistAdditions": [
        {"domain": "youtube.com", "reason": "video", "plan": "watch one on SHM", "minutes": 10,
         "timestamp": "2027-01-04T19:05:00"}],
        "processBlocklistExceptions": [{"process": "discord.exe", "reason": "ask Prem",
                                        "timestamp": "2027-01-04T19:06:00"}],
        "violationLog": [{"kind": "pause", "timestamp": "2027-01-04T19:07:00", "pauseNote": "dinner"},
                         {"kind": "pause", "timestamp": "2027-01-04T19:08:00", "pauseReason": "aside"}]}
    found = coach.submissions(status, [], {"lines@22:00": {"reason": "call"}}, [], NOW)
    text = "\n".join(t for _, t in found)
    assert len(found) == 5 and len({k for k, _ in found}) == 5
    for word in ("youtube.com", "watch one on SHM", "That time is over", "discord.exe", "dinner", "call"):
        assert word in text


def test_a_weak_reason_gets_a_question_and_the_site_closed(private):
    sessions = Sessions(domainWhitelistAdditions=[{"domain": "youtube.com", "reason": "need it",
                                                   "timestamp": "2027-01-04T19:05:00"}])
    heard = []
    coach.on_message(heard.append)
    coach.read_new(sessions, NOW, found=[])                     # first run only remembers
    found = [("site:1", "he opened youtube.com. Reason: need it")]
    assert coach.read_new(sessions, NOW, lambda *a, **k: None, found) is False      # Claude away: tried again
    answer = {"say": "Need it for what?", "close_sites": ["youtube.com", "usaco.org"]}
    assert coach.read_new(sessions, NOW, lambda *a, **k: answer, found) is True
    assert [m["text"] for m in heard] == ["Need it for what?"]
    assert sessions.status["domainWhitelist"] == []
    assert coach.read_new(sessions, NOW, lambda *a, **k: 1 / 0, found) is False     # read once
    assert "need it" in (private / f"Coach {NOW:%Y-%m-%d}.md").read_text(encoding="utf-8")


def test_his_answer_can_change_the_running_block(private, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 4, 19, 20)
    monkeypatch.setattr(coach, "datetime", Clock)
    (private / "plan-2027-01-04-0000.json").write_text(json.dumps({"blocks": [
        {"id": "p", "title": "Physics packet", "start": "19:00", "end": "19:50"}]}), encoding="utf-8")
    sessions = Sessions()
    coach.reply("this is way longer than I thought", sessions, NOW, lambda *a, **k: {
        "say": "Fine, 20 more.", "changes": [{"do": "resize", "id": "p", "minutes": 70}]})
    assert sessions.end == at("20:10")
    assert plan_inbox.load_blocks(str(private), NOW)[0]["end"] == at("20:10")
    assert [m["who"] for m in coach.thread()] == ["me", "claude"]


def watch(watcher, seconds, title="Reddit - Google Chrome", app="chrome.exe", start=0, **status):
    out = []
    for s in range(start, start + seconds, 2):
        out.append(watcher.tick(NOW + timedelta(seconds=s), {**STATUS, **status}, {"process_name": app, "title": title}))
    return out


def test_a_window_he_settles_on_is_judged_once_and_he_is_told():
    asked = []

    def ask(message, model=None, picture=None):
        asked.append(message)
        return {"verdict": "off", "say": "Reddit is not the packet."}
    watcher = coach.Watcher(ask)
    watch(watcher, 18)
    assert not asked                                       # just passing through
    watch(watcher, 300, start=18)
    assert len(asked) == 1
    said = [m["text"] for m in coach.thread()]
    assert said[0] == "Reddit is not the packet." and said[1].startswith("Still on Reddit") and len(said) == 2


def test_a_ticking_title_is_one_window_and_on_track_says_nothing():
    asked = []
    watcher = coach.Watcher(lambda *a, **k: asked.append(1) or {"verdict": "on"})
    for s in range(0, 200, 2):
        watcher.tick(NOW + timedelta(seconds=s), STATUS, {"process_name": "chrome.exe", "title": f"({s}) Canvas"})
    assert len(asked) == 1 and coach.thread() == []


@pytest.mark.parametrize("status, window", [
    ({"isActive": False}, {}), ({"isPaused": True}, {}), ({}, {"title": "Sign in - Google Accounts"}),
    ({}, {"app": "1Password.exe"}), ({}, {"title": "New tab - Google Chrome (Incognito)"})])
def test_never_looks_outside_a_block_or_at_private_things(status, window):
    watcher = coach.Watcher(lambda *a, **k: 1 / 0)
    assert set(watch(watcher, 60, **window, **status)) == {None}


def test_a_vague_title_gets_one_look_and_the_picture_is_gone(tmp_path):
    folder = tmp_path / "look"
    folder.mkdir()
    (folder / "window.jpg").write_bytes(b"x")
    answers = [{"verdict": "unsure"}, {"verdict": "off", "say": "That is a game."}]
    watcher = coach.Watcher(lambda *a, **k: answers.pop(0), look=lambda w: (str(folder), str(folder / "window.jpg")))
    watch(watcher, 30)
    assert coach.thread()[-1]["text"] == "That is a game." and not folder.exists()


def test_the_card_shows_the_talk_and_sends_an_answer(qtbot):
    from qt_ui.coach_card import CoachCard
    sent = []
    card = CoachCard(reply=sent.append)
    qtbot.addWidget(card)
    coach.say("claude", "Why Reddit?", NOW)
    card.refresh()
    assert card.talk.count() == 1
    card.entry.setText("oops")
    card._send()
    qtbot.waitUntil(lambda: sent == ["oops"] and card.send.isEnabled())


def test_a_new_quick_note_gets_a_block_on_a_later_day_once(private, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 4, 19, 20)
    monkeypatch.setattr(coach, "datetime", Clock)
    (private / "plan-2027-01-06-0000.json").write_text(json.dumps({"blocks": [
        {"id": "a", "title": "COSMOS", "start": "19:00", "end": "19:20"}]}), encoding="utf-8")
    edits = []
    monkeypatch.setattr(coach, "_edit_lists", edits.extend)
    monkeypatch.setattr(coach, "_lists", lambda: [])
    coach._save({"lists": ["quick note: get curtains"], "listsReviewed": "2027-01-04"})
    reader, old, new = coach.ListReader(), ["quick note: get curtains"], ["quick note: get curtains", "quick note: bio poster"]
    asked = []

    def ask(message, **_):
        asked.append(message)
        return {"say": "Poster is Wednesday 7:30.", "lists": [{"do": "add_board", "name": "bio poster", "importance": 7},
                                                              {"do": "delete_board", "name": "x"}],
                "changes": [{"do": "add", "day": "2027-01-06", "title": "Bio poster", "start": "19:30", "minutes": 40}]}

    def tick(seconds, lines):
        return reader.tick(Sessions(), NOW + timedelta(seconds=seconds), ask, lines)
    tick(0, old), tick(10, old)                                # nothing new
    assert not tick(20, new) and not tick(60, new) and not asked       # he may still be typing
    assert tick(90, new) and "bio poster" in asked[0]
    assert not tick(200, new) and len(asked) == 1
    assert edits == [{"do": "add_board", "name": "bio poster", "importance": 7}]      # a delete is not on the list
    wednesday = plan_inbox.load_blocks(str(private), datetime(2027, 1, 6))
    assert [b["title"] for b in wednesday] == ["COSMOS", "Bio poster"]


def test_a_day_without_a_plan_is_not_given_a_plan_of_one_block(private):
    assert coach._add_later({"do": "add", "day": "2027-01-09", "title": "x", "start": "19:30", "minutes": 40},
                            str(private), NOW) is False
    assert not list(private.glob("plan-*"))


def test_a_block_whose_task_is_gone_can_be_removed_but_not_the_running_one():
    assert "lines" not in times(coach.change_plan(DAY, [{"do": "remove", "id": "lines"}], NOW))
    assert coach.change_plan(DAY, [{"do": "remove", "id": "packet"}], NOW) is None


def test_work_goes_around_a_meal_and_only_the_running_block_can_push_one():
    day = DAY[:1] + [block("Food: dinner", "20:00", "20:45"), block("misses", "20:45", "21:15")]
    new = times(coach.change_plan(day, [{"do": "add", "title": "x", "start": "20:10", "minutes": 20}], NOW, "packet"))
    assert new.pop("Food: dinner") == "20:00-20:45"
    assert sorted(new.values()) == ["19:00-19:50", "20:45-21:05", "21:05-21:35"]
    new = times(coach.change_plan(day, [{"do": "resize", "id": "packet", "minutes": 75}], NOW, "packet"))
    assert new == {"packet": "19:00-20:15", "Food: dinner": "20:15-21:00", "misses": "21:00-21:30"}


def test_silence_from_claude_is_said_once_and_so_is_its_return(monkeypatch):
    monkeypatch.setattr(coach, "_failures", {"count": 0, "told": False})
    for ok in (False, True, False, False, False, False, True, True):
        coach._health(ok, NOW)
    said = [m["text"] for m in coach.thread()]
    assert len(said) == 2 and "isn't answering" in said[0] and said[1] == "I'm back."


def test_a_normal_day_never_meets_the_runaway_stop():
    watcher = coach.Watcher(lambda *a, **k: {"verdict": "on"})
    coach._save({"looks": 900, "looksDay": f"{NOW:%Y-%m-%d}"})
    assert watcher._spend(NOW)


def test_lines_from_before_get_time_too_once_a_day(monkeypatch):
    coach._save({"lists": ["quick note: get curtains"]})        # read, but nobody ever planned it
    monkeypatch.setattr(coach, "_progress", lambda now: ["usaco: 40 of 600 min this week"])
    monkeypatch.setattr(coach, "_lists", lambda: ["quick note: get curtains"])
    reader, asked = coach.ListReader(), []

    def ask(message, **_):
        asked.append(message)
        return None if len(asked) == 1 else {"say": ""}

    def tick(seconds):
        return reader.tick(Sessions(), NOW + timedelta(seconds=seconds), ask, ["quick note: get curtains"])
    tick(0)
    assert not tick(70) and not tick(80) and len(asked) == 1     # Claude was away: tried again later
    assert tick(70 + coach.RETRY_SECONDS) and "get curtains" in asked[1] and "40 of 600" in asked[1]
    assert not tick(1000) and len(asked) == 2
    tick(86400), tick(86400 + 70)
    assert len(asked) == 3


def test_progress_reads_the_real_tasks(isolate_state, isolate_config, tmp_path, monkeypatch):
    import tasks_store
    monkeypatch.setattr(tasks_store, "TASKS_PATH", str(tmp_path / "tasks.json"), raising=False)
    monkeypatch.setattr(tasks_store, "load_tasks", lambda: [{"id": "1", "name": "usaco", "targetMinutes": 600,
                                                             "recurrence": "weekly_total"}])
    assert coach._progress(NOW)[0].startswith("usaco: 0 of ")


def test_the_card_grows_upwards_and_keeps_every_message(qtbot):
    from PySide6.QtGui import QGuiApplication
    from qt_ui.coach_card import CoachCard, MARGIN
    card = CoachCard(reply=lambda text: None)
    qtbot.addWidget(card)
    coach.say("claude", "Why Reddit?", NOW)
    card.refresh()
    card.put_in_corner()
    card.show()
    bottom = QGuiApplication.primaryScreen().availableGeometry().bottom() - MARGIN
    for i in range(12):
        coach.say("me", f"answer number {i} " * (1 + i % 3 * 12), NOW)
        card.refresh()
        qtbot.wait(5)
        assert card.y() + card.height() == bottom
    assert card.talk.count() == 13 and card.scroll.verticalScrollBar().maximum() > 0


def test_nothing_is_added_before_a_days_first_block(private):
    """School days start with an empty morning; chores were once booked at 14:00, in class."""
    (private / "plan-2027-01-05-0000.json").write_text(json.dumps({"blocks": [
        {"id": "a", "title": "Anki", "start": "17:05", "end": "17:20"}]}), encoding="utf-8")
    add = {"do": "add", "day": "2027-01-05", "title": "chores", "minutes": 20}
    assert coach._add_later({**add, "start": "14:00"}, str(private), NOW) is False
    assert coach._add_later({**add, "start": "17:30"}, str(private), NOW) is True


def test_a_block_he_put_off_can_start_later_but_the_one_he_is_in_cannot():
    move = [{"do": "move", "id": "packet", "start": "19:35"}]
    assert times(coach.change_plan(DAY, move, NOW))["packet"].startswith("19:35")
    assert coach.change_plan(DAY, move, NOW, "packet") is None


FULL_DAY = [("lunch", "Food: lunch", "12:57", "14:00"), ("bb2", "Billboard II", "14:00", "14:50"), ("hoof", "Hoofball", "15:00", "15:50"),
            ("b1", "BREAK", "15:50", "16:10"), ("phys", "Physics: springs", "16:10", "16:50"), ("ev", "ExploraVision", "17:00", "17:20"),
            ("din", "Food: dinner", "17:30", "19:00"), ("pkt", "Packet", "19:00", "19:50"), ("free", "Free time", "22:30", "23:59")]


def full_day():
    return [{**block(i, start, end), "title": title} for i, title, start, end in FULL_DAY]


def test_a_put_off_block_really_moves_on_a_full_day():
    """Dec 31: 'let it start at 2:25' was answered with 'now starts at 14:25' and nothing moved."""
    new = times(coach.change_plan(full_day(), [{"do": "move", "id": "bb2", "start": "14:25"}], at("14:18")))
    assert new == {"lunch": "12:57-14:00", "bb2": "14:25-15:15", "hoof": "15:20-16:10", "b1": "16:10-16:20", "phys": "16:20-17:00",
                   "ev": "17:05-17:25", "din": "17:30-19:00", "pkt": "19:00-19:50", "free": "22:30-23:59"}


def test_no_answer_claims_a_move_that_did_not_happen(private):
    (private / "plan-2027-01-04-0000.json").write_text(json.dumps({"blocks": [
        {"id": "a", "title": "Calc", "start": "19:00", "end": "19:50"}]}), encoding="utf-8")
    asked = []

    def ask(message, **_):
        asked.append(message)
        return {"say": "Moved it.", "changes": [{"do": "move", "id": "nope", "start": "20:00"}]}
    coach._consider("x", Sessions(isActive=False), NOW, ask)
    assert len(asked) == 2 and "could not fit" in asked[1]
    assert "nothing moved" in coach.thread()[-1]["text"] and "Moved it" not in coach.thread()[-1]["text"]


def test_what_he_typed_in_a_box_is_in_the_talk_once(private):
    coach._save({"seen": []})
    found = [("hold:1", "He put off the 14:00 block. Reason: doing testing, let it start at 2:25"),
             ("off-1", "He booked days off, x to y")]
    answers = [None, {"say": "Fine."}]                    # Claude is away the first time
    for _ in range(2):
        coach.read_new(Sessions(), NOW, lambda *a, **k: answers.pop(0), found)
    assert [m["text"] for m in coach.thread()] == ["Put off the 14:00 block: doing testing, let it start at 2:25", "Fine."]
