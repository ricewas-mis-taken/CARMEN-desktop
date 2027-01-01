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
    ("play Yellow on Spotify", "song"), ("what's this song", "music"),
    ("pause my session", None), ("stop", None), ("play a game with me", None), ("play the video", None), ("play it", None), ("play my playlist for studying", None),
    ("what do I have next", None), ("move calc to five", None), ("play something chill", None), ("", None)])
def test_what_needs_no_thinking(said, kind):
    found = instant.find(said)
    assert (found[0] if found else None) == kind


def test_the_song_people_mean():
    songs = {"data": [{"title": "Sweater Weather", "artist": {"name": "Myles Smith"}, "rank": 700000},
                      {"title": "Sweater Weather (Karaoke Version)", "artist": {"name": "Party Tyme"}, "rank": 999999},
                      {"title": "Sweater Weather", "artist": {"name": "The Neighbourhood"}, "rank": 950000},
                      {"title": "Sweater Weather at Night", "artist": {"name": "X"}, "rank": 990000}]}
    get = lambda url: songs
    assert music.find("sweater weather", get) == ("Sweater Weather", "The Neighbourhood")
    assert music.find("sweater weather by Myles Smith", get) == ("Sweater Weather", "Myles Smith")

    def offline(url):
        raise OSError("offline")
    assert music.find("sweater weather", offline) == ("sweater weather", "")


def test_it_presses_play_on_that_one_and_no_other():
    rows = [("m", "Play Sweater Weather by Myles Smith"), ("x", "Sweater Weather"), ("n", "Play Sweater Weather by The Neighbourhood"), ("p", "Play")]
    assert hands_worker.song_button(rows, "Sweater Weather", "The Neighbourhood") == "n"
    assert hands_worker.song_button(rows[:2], "Sweater Weather", "The Neighbourhood") is None


def test_it_checks_that_the_right_song_is_on(isolate_state):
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

    def warm(folder=None):
        return made[0]
    monkeypatch.setattr(quick, "warm", warm)
    monkeypatch.setattr(quick.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(plan_inbox, "plan_folder", lambda: str(tmp_path))
    monkeypatch.setattr(quick, "_situation", lambda folder, now: {"Board": "essay", "Running": "nothing"})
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
    monkeypatch.setattr(quick, "_live", None)
    started = []

    class Dead:
        stdin, stdout = io.StringIO(), iter(())

        def poll(self):
            return 1

        def kill(self):
            pass
    monkeypatch.setattr(quick, "Live", lambda folder, plain=False: started.append(plain) or type("L", (), {
        "alive": False, "turns": 0, "folder": folder, "day": quick.datetime.now().date(), "close": lambda self: None})())
    quick.warm(str(tmp_path))
    quick.warm(str(tmp_path))
    assert started == [False, True]
