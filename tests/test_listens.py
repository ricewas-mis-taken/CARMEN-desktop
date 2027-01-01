"""Half sentences are waited for, promises are kept, and one program can be turned down alone."""
from datetime import datetime

import pytest

import dim
import instant
import later
import plan_actions
import voice_worker
import wake


@pytest.mark.parametrize("said, waits", [
    ("Can you confirm the obsidian brain received my notes up to", 1), ("can confirm in the brain there's something for", 1), ("move calc to", 1), ("and then I want the", 1),
    ("what time is it?", 0), ("Read me my day.", 0), ("pause my music", 0), ("play sweater weather", 0), ("no", 0), ("are you there", 0), ("What is that for?", 0),
    ("move my calc block back", 1)])
def test_half_a_sentence(said, waits):
    assert (wake.waits(said) > 0) == bool(waits)


def make(*texts):
    now, told, texts = [100.0], [], list(texts)
    e = voice_worker.Ears(lambda s: texts.pop(0), lambda **w: told.append(w), lambda: now[0])
    e.like_him = type("Him", (), {"known": True, "__call__": lambda self, s: True})()
    e.guess = True
    return e, told, now


def test_the_rest_is_put_behind_it():
    e, told, now = make("Claude, can you confirm the brain received my notes up to", "Today's lesson.")
    e.hear([0] * 32000)
    assert told == []
    now[0] += 1.2
    e.tick(talking=True)
    e.hear([0] * 16000)
    assert told == [{"heard": "can you confirm the brain received my notes up to Today's lesson."}]


def test_nothing_more_came():
    e, told, now = make("can you look if there is something for")
    e.hear([0] * 32000)
    now[0] += 1
    e.tick(False)
    assert told == []
    now[0] += 1
    e.tick(True)
    assert told == []                          # he goes on right now
    e.tick(False)
    assert told == [{"guess": "can you look if there is something for", "kind": "maybe"}]


def test_later_is_really_done():
    now = datetime(2026, 12, 31, 19, 20)
    assert later.add("19:28", "check his Gmail", now) == datetime(2026, 12, 31, 19, 28)
    assert later.add("08:00", "wake him", now).day == 1
    did, said = [], []
    do = lambda text: did.append(text) or "Three new mails."
    assert later.tick(do, said.append, now) == 0
    assert later.tick(do, said.append, now.replace(minute=29)) == 1 and "check his Gmail" in did[0] and said == ["Three new mails."]
    assert later.tick(do, said.append, now.replace(minute=30)) == 0 and len(later.waiting()) == 1
    later.tick(do, said.append, datetime(2027, 1, 1, 20, 0))
    assert "computer was off" in said[-1] and len(did) == 1


@pytest.mark.parametrize("said, app, to, by", [
    ("Raise the volume on Spotify.", "Spotify", None, 20), ("only lower the volume on Spotify specifically", None, None, None), ("lower the volume on Spotify specifically", "Spotify", None, -20),
    ("turn spotify down", "spotify", None, -20), ("turn Discord up by 10", "Discord", None, 10), ("lower the volume of spotify to 30", "spotify", 30, None)])
def test_one_program_alone(said, app, to, by, monkeypatch):
    import computer
    asked = []
    monkeypatch.setattr(computer, "set_app", lambda *a: asked.append(a) or f"{a[0]} is at 40 percent")
    found = instant.find(said)
    if app is None:
        return
    assert found[0] == "volume" and found[1]().endswith("is at 40 percent.")
    assert asked[0][0] == app and asked[0][1] == to and (by is None or asked[0][2] == by)


@pytest.mark.parametrize("said, update", [("relaunch my Carmen real quick", False), ("can you relaunch my Carmen real quick?", False), ("update and relaunch it.", True), ("update Carmen", True)])
def test_relaunch_and_update_just_happen(said, update, monkeypatch):
    asked = []
    monkeypatch.setattr(plan_actions, "_renew", lambda new, wait=4: asked.append(new) or "Relaunching Carmen, your session stays")
    assert "Back in a few seconds" in instant.find(said)[1]() and asked == [update]


def test_the_song_when_he_names_spotify_first():
    import music
    asked = []
    find, music.play_song = music.play_song, lambda q: asked.append(q) or "x"
    try:
        instant.find("can you go on Spotify and play Sweaterweather?")[1]()
    finally:
        music.play_song = find
    assert asked == ["Sweaterweather"]
