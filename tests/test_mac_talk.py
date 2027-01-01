"""Hold to talk, and the talk with Claude reaching the other computer."""
import os
import sys

import numpy as np
import pytest

import coach
import device_id
import sync_live
import voice
import voice_worker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mac-os"))


class Mic:
    open = 0

    def __init__(self, took):
        self.took = took

    def start(self):
        Mic.open += 1
        for _ in range(40):
            self.took(np.zeros((512, 1), dtype=np.float32), 512, None, None)

    def stop(self):
        pass

    def close(self):
        Mic.open -= 1


def test_the_mic_is_open_only_while_held():
    said = []
    held = voice_worker.Held(Mic, said.append, pytest.fail)
    assert Mic.open == 0
    held.press()
    held.press()
    assert Mic.open == 1
    held.release()
    held.release()
    assert Mic.open == 0 and len(said) == 1


def test_the_key_reports_down_and_up_once_each():
    from mac_os import hotkey_mac
    states, calls = iter([False, True, True, False, False]), []
    hotkey_mac._on_talk = calls.append
    left = [5]

    def running():
        left[0] -= 1
        return left[0] >= 0
    hotkey_mac.watch(lambda: next(states), sleep=lambda s: None, running=running)
    assert calls == [True, False]
    hotkey_mac._on_talk = None


def test_the_talk_goes_to_the_other_computer_once(monkeypatch, tmp_path):
    monkeypatch.setattr(coach, "STATE_PATH", str(tmp_path / "coach.json"))
    monkeypatch.setattr(voice, "SPOKEN", str(tmp_path / "spoken.json"))
    monkeypatch.setattr(sync_live, "CHAT_PUSHED_PATH", str(tmp_path / "pushed.txt"))
    line = {"at": "2026-12-31T10:00:00", "who": "me", "text": "move calc"}
    coach._save({"thread": [line, dict(line)]})          # twice over must still be one row: the cloud refuses the batch
    records, stamp = sync_live._gather_chat()
    assert len(records) == 1 and stamp == "2026-12-31T10:00:00"

    coach._save({})
    monkeypatch.setattr(device_id, "get_device_id", lambda: "the-mac")
    sync_live._apply_chat(records)
    sync_live._apply_chat(records)
    assert [m["text"] for m in coach.thread()] == ["move calc"]
    assert sync_live._gather_chat()[0] == []            # what came from there doesn't go back
