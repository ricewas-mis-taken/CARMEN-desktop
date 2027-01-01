"""A microphone that was off when Carmen started works as soon as it is on, without a relaunch."""
import pytest

import voice_worker


class Sound:
    """Like the sound library: it only knows the devices that were there when it was started."""
    def __init__(self, default=None):
        self.real, self.known, self.default, self.news = [], [], default, 0

    def _terminate(self):
        self.news += 1

    def _initialize(self):
        self.known = list(self.real)

    def query_devices(self, kind=None):
        if kind and (self.default is None or not self.known):
            raise ValueError("Error querying device -1")
        return self.known

    def InputStream(self, device=None, **_kw):
        if not self.known or device is None and self.default is None:
            raise ValueError("Error querying device -1")
        return "default" if device is None else device


def test_it_is_heard_once_it_is_plugged_in():
    sound = Sound(default=0)
    mic = voice_worker.Microphone(sound)
    with pytest.raises(RuntimeError, match="no microphone is on"):
        mic.open(None)
    sound.real = [{"max_input_channels": 1}]
    assert mic.open(None) == "default" and mic.open(None) == "default" and sound.news == 2


def test_one_windows_has_not_chosen_is_used():
    sound = Sound()
    sound.real = [{"max_input_channels": 0}, {"max_input_channels": 2}]
    assert voice_worker.Microphone(sound).open(None) == 1


def test_it_never_cuts_off_what_carmen_is_saying():
    sound = Sound(default=0)
    sound.real = [{"max_input_channels": 1}]
    mic = voice_worker.Microphone(sound)
    with mic.playing, pytest.raises(ValueError):
        mic.open(None)
    assert sound.news == 0
