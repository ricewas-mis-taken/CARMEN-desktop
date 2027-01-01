"""Everything else gets quiet while Claude talks, and comes back to what it was."""
import json
import time

import dim


class Sound:
    def __init__(self, name, level):
        self.name, self.level = name, level

    def get(self):
        return self.level

    def set(self, level):
        self.level = level


def wait(what):
    until = time.monotonic() + 3
    while not what():
        assert time.monotonic() < until
        time.sleep(0.01)


def test_down_while_it_talks_and_back_afterwards(tmp_path):
    game, music, silent = Sound("game", 1.0), Sound("spotify", 0.5), Sound("x", 0.0)
    path = tmp_path / "dimmed.json"
    d = dim.Dimmer(str(path), lambda: [game, music, silent], tail=0.15)
    d.down()
    wait(lambda: abs(game.level - 0.2) < 0.001 and abs(music.level - 0.1) < 0.001)
    assert path.exists() and silent.level == 0
    d.up()
    d.down()                                       # the next sentence: no jump up in between
    time.sleep(0.25)
    assert abs(game.level - 0.2) < 0.001
    d.up()
    wait(lambda: game.level == 1.0 and music.level == 0.5)
    wait(lambda: not path.exists())


def test_his_own_change_stays(tmp_path):
    game = Sound("game", 1.0)
    d = dim.Dimmer(str(tmp_path / "d.json"), lambda: [game], tail=0.05)
    d.down()
    wait(lambda: abs(game.level - 0.2) < 0.001)
    game.level = 0.6
    d.up()
    time.sleep(0.4)
    assert game.level == 0.6


def test_after_a_crash_or_when_it_is_closed_nothing_stays_quiet(tmp_path):
    game = Sound("game", 0.16)
    path = tmp_path / "d.json"
    path.write_text(json.dumps({"game": [0.8, 0.16]}))
    d = dim.Dimmer(str(path), lambda: [game])
    wait(lambda: game.level == 0.8)
    d.down()
    wait(lambda: abs(game.level - 0.16) < 0.001)
    d.close()
    assert game.level == 0.8 and not path.exists()


def test_without_a_sound_device_it_just_talks(tmp_path):
    def none():
        raise OSError("no device")
    d = dim.Dimmer(str(tmp_path / "d.json"), none, tail=0.01)
    d.down()
    d.up()
    d.close()
