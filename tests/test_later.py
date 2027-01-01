"""Reminders: at a time, and when something happens."""
from datetime import datetime, timedelta

import pytest

import instant
import later

NOW = datetime(2026, 12, 31, 21, 47)


@pytest.fixture(autouse=True)
def own(tmp_path, monkeypatch):
    monkeypatch.setattr(later, "STATE_PATH", str(tmp_path / "later.json"))
    monkeypatch.setattr(later, "CHAT_SECONDS", 0)


@pytest.mark.parametrize("said, kind, when, what", [
    ("remind me to take the pizza out in 10 minutes", "at", NOW + timedelta(minutes=10), "take the pizza out"),
    ("Remind me in twenty minutes to call mom.", "at", NOW + timedelta(minutes=20), "call mom"),
    ("can you remind me in an hour to drink water", "at", NOW + timedelta(hours=1), "drink water"),
    ("remind me at 11 to go to bed", "at", datetime(2026, 12, 31, 23, 0), "go to bed"),
    ("remind me at 7:30 am to pack my bag", "at", datetime(2027, 1, 1, 7, 30), "pack my bag"),
    ("set a timer for 5 minutes", "at", NOW + timedelta(minutes=5), "your 5 minute timer is up"),
    ("remind me when this chat is finished", "when", "chat_done", "the chat is finished"),
    ("remind me to check the code when the claude chat is done", "when", "chat_done", "check the code"),
    ("Remind me to tell him that this chat was finished once Claude is done", "when", "chat_done", "tell him that this chat was finished"),
    ("remind me to stretch when my block ends", "when", "block_end", "stretch")])
def test_what_he_says(said, kind, when, what):
    assert later.parse(said, NOW) == (kind, when, what)
    assert instant.find(said)[0] == "reminder"


@pytest.mark.parametrize("said", ["remind me to check canvas tomorrow at 9", "remind me to call mom", "what did you remind me of", "remind me at 99 to x"])
def test_what_takes_thinking(said):
    assert later.parse(said, NOW) is None


def chats(*busy):
    return lambda: {key: {"name": key, "status": "busy" if on else "idle"} for key, on in zip(("Website", "Bot"), busy)}


def run(now=NOW, **k):
    said = []
    later.tick(lambda t: "did it", said.append, now, apps=k.get("apps", lambda: []), status=k.get("status", dict), chats=k.get("chats", chats()))
    return said


def test_a_reminder_is_said_and_nothing_is_done():
    assert later.remind("at", NOW + timedelta(minutes=10), "pizza", NOW) == "I'll remind you at 21:57"
    assert run() == [] and run(NOW + timedelta(minutes=10)) == ["Reminder: pizza"] and run(NOW + timedelta(minutes=20)) == []


def test_it_waits_until_the_chat_that_was_working_is_really_finished():
    assert later.add_when("chat_done", "tell him", now=NOW, chats=chats(True, False)) == "when Website is done"
    for busy in (True, True, False, True, False):             # it pauses for a moment between two steps
        assert run(chats=chats(busy, False)) == []
    assert run(chats=chats(False, False)) == ["Reminder: tell him (Website is finished)"] and later.waiting() == []


def test_each_working_chat_is_named_as_it_finishes():
    assert later.add_when("chat_done", "the chat is finished", now=NOW, chats=chats(True, True)) == "when Website and Bot are done"
    assert run(chats=chats(False, True)) == [] and run(chats=chats(False, True)) == ["Reminder: your Website chat is finished"]
    assert [d["chat"] for d in later.waiting()] == ["Bot"]


def test_nothing_working_is_said_at_once_and_not_being_able_to_ask_is_not_finished():
    with pytest.raises(ValueError):
        later.add_when("chat_done", "look", now=NOW, chats=chats(False, False))
    later.add_when("chat_done", "look", now=NOW, chats=chats(True))

    def away():
        raise ValueError("no Claude")
    assert run(chats=away) == [] and run(chats=away) == [] and run(chats=away) == [] and later.waiting()


def test_blocks_and_programs():
    later.add_when("block_end", "stretch", now=NOW, status={"isActive": True, "sessionId": 1})
    later.add_when("app_closes", "save the clip", app="roblox", now=NOW)
    on = {"isActive": True, "sessionId": 1}
    assert run(status=lambda: on, apps=lambda: ["RobloxPlayerBeta.exe"]) == []
    assert run(status=lambda: on, apps=lambda: []) == ["Reminder: save the clip"]
    assert run(status=lambda: {"isActive": True, "sessionId": 2}) == ["Reminder: stretch"]
    with pytest.raises(ValueError, match="no block"):
        later.add_when("block_end", "x", status={"isActive": False})


def test_what_never_comes_is_given_up_and_what_he_takes_back_is_gone():
    later.add_when("app_opens", "say hi", app="zoom", now=NOW)
    assert "stopped waiting" in run(NOW + timedelta(hours=30))[0] and later.waiting() == []
    later.remind("at", NOW + timedelta(hours=1), "call mom", NOW)
    assert "call mom" in later.words() and later.drop("the mom one") == "call mom" and later.words() == "nothing is waiting"
