"""Small visual faults found by rendering every screen offscreen."""
import sys

from qt_ui import picker_dialogs, scribe_tab


def test_app_name_is_not_repeated():
    assert picker_dialogs.app_label("Discord", "Discord") == "Discord"
    assert picker_dialogs.app_label("Google Chrome", "chrome.exe") == "Google Chrome (chrome.exe)"


def test_shortcuts_are_named_for_this_computer(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert scribe_tab._keys("Front  (Ctrl+Shift+])") == "Front  (⇧⌘])"
    monkeypatch.setattr(sys, "platform", "win32")
    assert scribe_tab._keys("Undo  (Ctrl+Z)") == "Undo  (Ctrl+Z)"
