"""Small popups that float over other apps (Qt.Tool windows) and must still appear on a Mac.

On macOS a Qt.Tool window is an NSPanel that hides itself whenever Carmen is not the active app. Carmen
is a menu-bar app there and is usually NOT active (you pause from the menu-bar panel or from another app),
so these popups opened and vanished at once. Windows has no such rule. keep_visible() turns the hiding off;
bring_up() shows the popup and, on a Mac, activates Carmen so the popup can take typing."""
import sys

from PySide6.QtCore import Qt


def keep_visible(widget):
    if sys.platform == "darwin":
        widget.setAttribute(Qt.WA_MacAlwaysShowToolWindow, True)


def bring_up(widget, activate=True):
    widget.show()
    widget.raise_()
    if sys.platform == "darwin" and activate:
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
        widget.activateWindow()
