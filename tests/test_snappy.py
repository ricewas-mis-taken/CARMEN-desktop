"""Answers that start at once: what needs no Claude, the one that stays awake, and the right song."""
import io
import json
import time

import pytest

import assistant
import coach
import hands
import hands_worker
import instant
import music
import plan_inbox
import quick
import voice


@pytest.mark.parametrize("said, kind", [
    ("pause my music", "music"), ("Pause the music.", "music"), ("can you pause the song for me", "music"), ("skip this song", "music"), ("next song", "music"), ("skip", "music"),
    ("turn it up", "music"), ("make it quieter", "music"), ("play my music", "music"), ("volume 40", "volume"), ("set the volume to 30 percent", "volume"), ("mute", "music"),
    ("play sweater weather", "song"), ("can you play sweater weather?", "song"), ("put on Blinding Lights by The Weeknd", "song"), ("change the song to Yellow", "song"),
    ("play Yellow on Spotify", "song"), ("what's this song", "music"), ("lower my volume by ten", "volume"), ("Increase the volume by two steps.", "volume"), ("paused by music", "music"),
    ("pause my session", None), ("stop", None), ("play a game with me", None), ("play the video", None), ("play it", None), ("play my playlist for studying", "song"),
    ("what do I have next", None), ("move calc to five", None), ("play something chill", "song"), ("", None)])
def test_what_needs_no_thinking(said, kind):
    found = instant.find(said)
    assert (found[0] if found else None) == kind


def test_the_song_people_mean():
    songs = {"data": [{"title": "Sweater Weather", "artist": {"name": "Myles Smith"}, "rank": 700000},
                      {"title": "Sweater Weather (Karaoke Version)", "artist": {"name": "Party Tyme"}, "rank": 999999},
                      {"title": "Sweater Weather", "artist": {"name": "The Neighbourhood"}, "rank": 950000},
                      {"title": "Sweater Weather at Night", "artist": {"name": "X"}, "rank": 990000}]}
    get = lambda url: songs
    assert music.find("sweater weather", get) == music.find("Sweaterweather", get) == ("Sweater Weather", "The Neighbourhood")
    assert music.find("sweater weather by Myles Smith", get) == ("Sweater Weather", "Myles Smith")

    def offline(url):
        raise OSError("offline")
    assert music.find("sweater weather", offline) == ("sweater weather", "")


def test_it_presses_play_on_that_one_and_no_other():
    rows = [("m", "Play Sweater Weather by Myles Smith"), ("x", "Sweater Weather"), ("n", "Play Sweater Weather by The Neighbourhood"), ("p", "Play")]
    assert hands_worker.song_button(rows, "Sweater Weather", "The Neighbourhood") == "n"
    assert hands_worker.song_button(rows[:2], "Sweater Weather", "The Neighbourhood") is None


def test_it_checks_that_the_right_song_is_on(isolate_state, monkeypatch):
    import dj
    monkeypatch.setattr(dj, "do", lambda *a: (_ for _ in ()).throw(dj.Away("not connected")))
    jobs = []
    on = lambda title: lambda: {"title": title, "artist": "The Neighbourhood", "playing": True}
    play = lambda title: music.play_song("Sweater Weather", "The Neighbourhood", order=jobs.append, playing=on(title), sleep=lambda s: None)
    assert play("Sweater Weather") == "Sweater Weather by The Neighbourhood." and jobs[0]["artist"] == "The Neighbourhood"
    with pytest.raises(ValueError, match="something else"):
        play("Daddy Issues")


def test_music_from_claude_needs_no_second_round(monkeypatch):
    monkeypatch.setattr(hands, "_strip", lambda on_gui: None)
    monkeypatch.setattr(music, "control", lambda what: f"did {what}")
    reply = '```carmen\n[{"do":"music","what":"pause"}]\n```\nPaused it.'
    assert hands.finish("x", reply, lambda w: w(), None, lambda *a: pytest.fail("asked again")) == ("Paused it.", ["did pause"])


class Process:
    """Claude Code with its input and output."""
    def __init__(self, *answers):
        self.stdin, self.killed, self._answers = self, False, list(answers)
        self.sent, self._lines = [], []
        self.stdout = iter(self._out, None)

    def _out(self):
        while not self._lines:
            if self.killed:
                return None
            time.sleep(0.005)
        return self._lines.pop(0)

    def write(self, line):
        self.sent.append(json.loads(line))
        answer = self._answers.pop(0)
        for event in answer:
            self._lines.append(json.dumps(event) + "\n")

    def flush(self):
        pass

    def poll(self):
        return 1 if self.killed else None

    def kill(self):
        self.killed = True


def words(*parts):
    start = [{"type": "stream_event", "event": {"type": "message_start"}}]
    return start + [{"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": p}}} for p in parts] + [
        {"type": "result", "result": "".join(parts)}]


@pytest.fixture
def live(monkeypatch, tmp_path, isolate_state):
    made = []

    def warm(folder=None, kind="quick"):
        return made[0]
    monkeypatch.setattr(quick, "warm", warm)
    monkeypatch.setattr(quick.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(quick, "_situation", lambda folder, now, lately=7: {"Board": "essay", "Running": "nothing"})
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(coach, "_listeners", [])

    def start(*answers):
        process = Process(*answers)
        made.append(quick.Live(str(tmp_path), popen=lambda *a, **k: process))
        return process
    return start


def test_one_process_answers_everything_and_hears_things_once(live, tmp_path):
    process = live(words("Paris."), words("Rome."))
    assert quick.ask(str(tmp_path), "capital of France") == (True, "Paris.")
    assert quick.ask(str(tmp_path), "and Italy") == (True, "Rome.")
    first, second = (m["message"]["content"][-1]["text"] for m in process.sent)
    assert "Board: essay" in first and "Board" not in second and "Lucas: and Italy" in second


def test_it_talks_before_it_is_finished(live, tmp_path):
    said = []
    speaker = quick.Speaker(lambda sentence, asks: said.append((sentence, asks)))
    for so_far in ("He", "He died in 1519. In Fr", "He died in 1519. In France. Why"):
        speaker.heard(so_far)
    assert said == [("He died in 1519.", False), ("In France.", False)]
    speaker.heard("He died in 1519. In France. Why do you ask?", over=True)
    assert said[-1] == ("Why do you ask?", True)
    for silent in ("IGNORE", "IG", "```carmen\n[]\n```\nDone. Really.", "PLANNER"):
        quiet = quick.Speaker(lambda *a: pytest.fail("spoke"))
        quiet.heard(silent)
        quiet.heard(silent, over=True)


def test_a_reply_goes_through_it_and_is_said_once(live, monkeypatch):
    live(words("May 2, 1519. ", "In France."), words("IGNORE"), words("You're free at six."))
    spoken = []
    monkeypatch.setattr(voice, "speaker", lambda: quick.Speaker(lambda s, asks: spoken.append(s)))
    assert coach.reply("when did Leonardo die") is True
    assert spoken == ["May 2, 1519.", "In France."]
    assert coach.thread()[-1]["text"] == "May 2, 1519. In France." and coach.thread()[-1]["spoken"] and voice.speaks(coach.thread()[-1])
    assert coach.reply("pass the salt", overheard="maybe not you") is False and len(coach.thread()) == 2
    assert coach.reply("when am I free", overheard="maybe not you") is True and [m["who"] for m in coach.thread()] == ["me", "claude"] * 2


def test_music_never_waits_for_claude(monkeypatch, tmp_path, isolate_state):
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(coach, "_listeners", [])
    monkeypatch.setattr(music, "control", lambda what, amount=None: "Paused.")
    monkeypatch.setattr(assistant, "handle", lambda *a, **k: pytest.fail("asked Claude"))
    assert coach.reply("pause my music") and coach.thread()[-1]["text"] == "Paused."


def test_an_old_claude_code_gets_the_plain_start(monkeypatch, tmp_path):
    monkeypatch.undo()
    monkeypatch.setattr(quick, "RULES_PATH", str(tmp_path / "r.txt"))
    monkeypatch.setattr(quick.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(quick, "_live", {})
    started = []

    class Dead:
        stdin, stdout = io.StringIO(), iter(())

        def poll(self):
            return 1

        def kill(self):
            pass
    monkeypatch.setattr(quick, "Live", lambda folder, plain=False, kind="quick": started.append(plain) or type("L", (), {
        "alive": False, "turns": 0, "folder": folder, "day": quick.datetime.now().date(), "close": lambda self: None})())
    quick.warm(str(tmp_path))
    quick.warm(str(tmp_path))
    assert started == [False, True]


def test_hard_questions_go_to_the_stronger_one():
    for text in ("why does my binary search loop forever", "explain SHM energy", "should I do physics or calc first"):
        assert quick.hard(text)
    for text in ("what do I have next", "how is the Qualcomm stock today", "push that back ten minutes", "how old is LeBron"):
        assert not quick.hard(text)


def test_a_price_is_looked_up_before_claude_is_asked():
    import facts
    asked = []

    def get(url):
        asked.append(url)
        if "search" in url:
            return {"quotes": [{"symbol": "QCOM", "shortname": "QUALCOMM", "quoteType": "EQUITY"}]}
        return {"chart": {"result": [{"meta": {"regularMarketPrice": 99.0, "chartPreviousClose": 100.0, "currency": "USD", "regularMarketTime": 1798750800}}]}}
    assert "QUALCOMM: 99.00 USD, -1.00% on the day" in facts.look_up("how is the Qualcomm stock today?", get)
    assert "q=Qualcomm" in asked[0]
    asked.clear()
    facts.look_up("How how was the stock market today?", get)
    assert len(asked) == 3 and not any("search" in u for u in asked)
    assert facts.look_up("How's NASDAQ today ?", get).count("99.00") == 1
    assert facts.look_up("what do I have next", get) == "" and facts.look_up("how is the market", lambda u: 1 / 0) == ""


# --- what he asks for goes in ---

def at(hour, minute=0):
    from datetime import datetime
    return datetime(2026, 12, 31, hour, minute)


def full_evening():
    b = lambda i, title, start, end: {"id": i, "title": title, "todo": "", "start": start, "end": end, "sites": [], "apps": []}
    return [b("t", "Three Logos", at(18, 25), at(18, 48)), b("p", "Physics", at(18, 48), at(19, 28)), b("h", "Hoofball", at(19, 28), at(20, 18)), b("x", "BREAK", at(20, 18), at(20, 28)),
            b("k", "Kayaking", at(20, 28), at(21, 33)), b("s", "TypeSense", at(21, 33), at(22, 55)), b("f", "Free time: New Year's Eve", at(22, 55), at(23, 59))]


def test_anki_goes_in_even_on_a_full_evening():
    now = at(18, 34)
    new, anki = coach.make_room(full_evening(), "Chinese Anki", "", 15, None, now)
    times = {b["title"]: (f"{b['start']:%H:%M}", f"{b['end']:%H:%M}") for b in new}
    assert times["Chinese Anki"] == ("22:55", "23:10") and times["Free time: New Year's Eve"] == ("23:10", "23:59") and times["Physics"] == ("18:48", "19:28")
    assert coach.make_room(full_evening(), "Anki", "", 15, at(23, 0), now)[1]["start"] == at(22, 55)
    gap = [b for b in full_evening() if b["id"] != "k"]
    assert coach.make_room(gap, "Anki", "", 15, None, now)[1]["start"] == at(20, 28)
    late = full_evening()[:-1] + [{**full_evening()[-1], "id": "w", "title": "More work", "end": at(23, 59)}]
    late[3]["end"] = late[3]["start"] + (at(1, 20) - at(1))
    assert coach.make_room(late, "Anki", "", 15, None, now)[1]["start"] == at(20, 18)


def test_the_weather_is_looked_up_too():
    import facts
    asked = []

    def get(url):
        asked.append(url)
        if "ipwho" in url:
            return {"city": "San Diego", "latitude": 32.7, "longitude": -117.1}
        if "geocoding" in url:
            return {"results": [{"name": "Brian Head", "admin1": "Utah", "latitude": 37.7, "longitude": -112.8}]} if "Brian%20Head" in url else {}
        return {"current": {"temperature_2m": 61.2, "weather_code": 3}, "daily": {
            "time": ["2026-12-31", "2027-01-01"], "weather_code": [3, 75], "temperature_2m_max": [63, 20], "temperature_2m_min": [50, 5], "precipitation_sum": [0, 1.2],
            "snowfall_sum": [0, 11], "precipitation_probability_max": [10, 95], "wind_gusts_10m_max": [12, 55]}}
    facts._here.clear()
    line = facts.look_up("what's the weather like tomorrow?", get)
    assert "Weather in San Diego, now 61 F and cloudy" in line and "Fri Jan 01: heavy snow, 5 to 20 F, 95% chance, 1.2 in water, 11 in snow, gusts 55 mph" in line
    assert "Brian Head, Utah" in facts.look_up("It will it be snowing in Brianhead?", get)


def spotify(monkeypatch, search_works=True, running=True):
    """A stand-in for Windows with Spotify behind his game."""
    from types import SimpleNamespace as Box
    log, rows = [], []

    class C:
        def __init__(self, kind, name, patterns=None, pid=1, handle=0):
            self.ControlTypeName, self.Name, self.ProcessId, self.NativeWindowHandle, self._p = kind + "Control", name, pid, handle, patterns or {}

        def GetPattern(self, n):
            return self._p.get(n)
    button = lambda who: C("Button", f"Play Sweater Weather by {who}", {2: Box(Invoke=lambda: log.append("took the keyboard")), 6: Box(DoDefaultAction=lambda waitTime: log.append(f"pressed {who}"))})

    def search(text, waitTime):
        log.append(f"searched {text}")
        if search_works:
            rows.extend([button("Myles Smith"), button("The Neighbourhood")])
        return True
    box = C("ComboBox", "What do you want to play?", {1: Box(IsReadOnly=False, SetValue=lambda t: log.append("took the keyboard")), 6: Box(SetValue=search)})
    window, game = C("Pane", "Spotify Premium", pid=1, handle=11), C("Window", "Rivals", pid=2, handle=12)
    windows = [game] + ([window] if running else [])
    ids = Box(ValuePattern=1, InvokePattern=2, TogglePattern=3, SelectionItemPattern=4, ExpandCollapsePattern=5, LegacyIAccessiblePattern=6, WindowPattern=7)
    ui = Box(PatternId=ids, GetRootControl=lambda: Box(GetChildren=lambda: windows), GetForegroundControl=lambda: game, WalkControl=lambda w, maxDepth: [(c, 1) for c in [box] + rows],
             SetForegroundWindow=lambda h: log.append(f"front {h}"), IsIconic=lambda h: True, ShowWindow=lambda h, how: log.append(f"show {h} {how}"))

    def run(command, **k):
        log.append(command[-1])
        rows.extend([button("The Neighbourhood")])
    now = [0.0]
    worker = hands_worker.Worker(ui, {1: "Spotify.exe", 2: "rivals.exe"}.get, run=run, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0],
                                 begin=lambda command: log.append("started " + command[-1]) or windows.append(window))
    monkeypatch.setattr(worker, "_spotify_program", lambda: "Spotify.exe")
    monkeypatch.setattr(worker, "_write_down", lambda *a: None)
    return worker, log


def test_a_song_plays_without_spotify_coming_up(monkeypatch):
    worker, log = spotify(monkeypatch)
    assert worker.do({"do": "play_song", "title": "Sweater Weather", "artist": "The Neighbourhood"}) == {"said": "Playing Sweater Weather"}
    assert log == ["searched Sweater Weather The Neighbourhood", "pressed The Neighbourhood"]
    worker, log = spotify(monkeypatch, running=False)
    worker.do({"do": "play_song", "title": "Sweater Weather", "artist": "The Neighbourhood"})
    assert log[0] == "started --minimized" and "pressed The Neighbourhood" in log and not any("spotify:" in x for x in log)


def test_spotify_never_comes_up_when_the_song_cannot_be_played(monkeypatch):
    worker, log = spotify(monkeypatch, search_works=False)
    with pytest.raises(ValueError, match="play button"):
        worker.do({"do": "play_song", "title": "Sweater Weather", "artist": "The Neighbourhood"})
    assert log == ["searched Sweater Weather The Neighbourhood"]


def test_a_minimized_spotify_is_woken_under_everything_and_put_away_again(monkeypatch):
    from types import SimpleNamespace as Box
    worker, log = spotify(monkeypatch)

    def placed(h, place):
        place[1] = 2          # it was maximized before
        return 1
    worker._user32 = Box(GetForegroundWindow=lambda: 12, ShowWindow=lambda h, how: log.append(f"show {how}"), SetWindowPos=lambda h, after, *a: log.append(f"under {after}"),
                         GetWindowPlacement=placed, SetWindowPlacement=lambda h, p: log.append(f"as it was {p[1]} {p[2]}"))
    worker.do({"do": "play_song", "title": "Sweater Weather", "artist": "The Neighbourhood"})
    assert log == ["show 4", "under 1", "searched Sweater Weather The Neighbourhood", "pressed The Neighbourhood", "show 7", "as it was 2 7"]
