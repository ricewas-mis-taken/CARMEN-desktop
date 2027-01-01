"""He talks over it: it is quiet at once, listens, and nothing of the old answer comes after."""
import threading
import time

import numpy as np
import pytest

import coach
import quick
import voice
import voice_worker
import wake


@pytest.mark.parametrize("said, yes", [("no", 1), ("No, no.", 1), ("shut up", 1), ("shut the fuck up", 1), ("wait wait", 1), ("okay stop", 1), ("hold on", 1), ("bro stop", 1), ("stop talking", 1),
                                       ("no the other song please play it", 0), ("no?", 0), ("what about tomorrow", 0), ("", 0)])
def test_what_only_means_be_quiet(said, yes):
    assert wake.cuts_off(said) == bool(yes)


def room(speakers, him_at=None, share=0.25, delay=5, noise=0.003, seconds=8, him=0.12):
    """Claude talks for `seconds`, heard by the microphone at `share` of its loudness. When does Barge think he talks?"""
    rng, b, out, loud = np.random.default_rng(1), voice_worker.Barge(), [], []
    for _ in range(60):
        b.silence(noise)
    for i in range(int(seconds / 0.032)):
        now = 100 + i * 0.032
        level = abs(np.sin(i / 3.1)) * 0.2 * (0.3 + 0.7 * rng.random()) * speakers
        loud.append(level)
        b.played(now, level)
        echo = share * (loud[i - delay] if i >= delay else 0) * (0.7 + 0.6 * rng.random())
        mine = him * (0.5 + 0.5 * rng.random()) if him_at is not None and him_at <= i * 0.032 < him_at + 0.6 else 0
        if b.heard(now, float(np.hypot(np.hypot(echo, mine), noise * (0.7 + 0.6 * rng.random())))):
            out.append(i * 0.032)
            b._loud = []
    return out


def test_it_does_not_interrupt_itself_but_hears_him():
    assert room(1, share=0.25) == [] and room(1, share=0.05) == [] and room(1, share=0.0) == []
    for share in (0.0, 0.05, 0.25):
        heard = room(1, him_at=4.0, share=share, him=0.1 if share < 0.1 else 0.22)
        assert heard and 4.0 <= heard[0] <= 4.45, (share, heard)


@pytest.fixture
def mouth():
    said, playing = [], threading.Event()

    def play(samples, rate, hush):
        said.append(samples)
        playing.set()
        for _ in range(40):
            if hush.is_set():
                said.append("cut")
                return
            time.sleep(0.005)
    m = voice_worker.Mouth(lambda s: (s, 1), play, lambda text: said.append("over"))
    return m, said, playing


def wait(what):
    until = time.monotonic() + 3
    while not what():
        assert time.monotonic() < until
        time.sleep(0.005)


def test_held_and_gone_on_with_or_dropped(mouth):
    m, said, playing = mouth
    m.say("First one. Second one.")
    wait(playing.is_set)
    m.hold()
    wait(lambda: "cut" in said)
    time.sleep(0.05)
    assert said == ["First one.", "cut"]
    m.go_on()
    wait(lambda: "over" in said)
    assert said == ["First one.", "cut", "First one.", "Second one.", "over"]
    said.clear()
    playing.clear()
    m.say("Third. Fourth.")
    m.say("Fifth.")
    wait(playing.is_set)
    m.hold()
    m.hush()
    wait(lambda: "over" in said)
    time.sleep(0.05)
    assert "Fourth." not in said and "Fifth." not in said
    m.say("New.")
    wait(lambda: "New." in said)


def ears(text, him=True):
    told, stays = [], []
    e = voice_worker.Ears(lambda s: text, lambda **w: told.append(w), lambda: 50.0, like_him=lambda s: him)
    e.says("Tomorrow is a storm with rain")
    e.cut = stays.append
    e.hear([0] * 9000)
    return told, stays


def test_what_was_said_over_it_decides():
    assert ears("No.") == ([{"stop": True, "said": "No.", "over": True}], [True])
    assert ears("shut up", him=False)[1] == [True] and ears("Jennifer.")[0][0]["stop"]
    assert ears("no, I meant the weather in Utah.") == ([{"heard": "no, I meant the weather in Utah."}], [True])
    assert ears("a storm with") == ([], [False])                          # only itself
    assert ears("did you see that", him=False) == ([], [False])           # somebody else
    assert ears("") == ([], [False])


def test_the_rest_of_a_cut_off_answer_is_not_said(monkeypatch):
    said, cut = [], []
    monkeypatch.setattr(voice, "_say", lambda text, expect=False: said.append(text) or True)
    monkeypatch.setattr(voice, "_send", lambda **k: True)
    monkeypatch.setattr(quick, "interrupt", lambda: cut.append(1))
    started, go = threading.Event(), threading.Event()

    def answer(text):
        voice.speaks({"who": "claude", "text": "One."})
        started.set()
        go.wait(3)
        voice.speaks({"who": "claude", "text": "Two."})
        go.clear()
    voice.heard("tell me something", reply=answer)
    assert started.wait(3)
    voice._event({"stop": True, "said": "shut up", "over": True})
    go.set()
    wait(lambda: not voice._state["asked"])
    assert said == ["One."] and cut
    voice.heard("again", reply=lambda text: voice.speaks({"who": "claude", "text": "Three."}))
    wait(lambda: "Three." in said)


def test_no_while_it_thinks_stops_it_too(monkeypatch):
    monkeypatch.setattr(voice, "settings", lambda: {"speak": True, "listen": True, "guess": True, "speed": 1.3, "voice": "Heart"})
    cut = []
    monkeypatch.setattr(voice, "cut_off", lambda: cut.append(1))
    monkeypatch.setitem(voice._state, "asked", True)
    assert voice.guessed("never mind", "", lambda *a, **k: pytest.fail("asked"), lambda: False, now=5) is False and cut


def test_claude_is_told_to_stop_writing(tmp_path, monkeypatch):
    from test_snappy import Process
    process = Process()
    process._answers = [[{"type": "result", "result": "half an ans", "is_error": True}], []]
    live = quick.Live.__new__(quick.Live)
    live._process, live._lines, live.turns, live.first = process, __import__("queue").Queue(), 0, ""
    threading.Thread(target=live._read, daemon=True).start()
    write = process.write

    def writes(line):
        write(line)
        live.cut = True
    process.write = writes
    with pytest.raises(quick.Cut):
        live.ask("hi")
    process.write = write
    live.interrupt()
    assert process.sent[-1]["request"] == {"subtype": "interrupt"}
