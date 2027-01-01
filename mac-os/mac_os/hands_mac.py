"""The Mac's Accessibility API dressed as the few parts of Windows' UI Automation that hands_worker.Worker uses, so that
what Claude may do, and how it does it, is one piece of code on both."""
import time

from AppKit import NSEvent, NSRunningApplication, NSWorkspace
from ApplicationServices import (
    AXUIElementCopyActionNames,
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementCreateSystemWide,
    AXUIElementIsAttributeSettable,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    AXUIElementGetPid,
    AXUIElementSetMessagingTimeout,
)
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventKeyboardSetUnicodeString,
    CGEventPost,
    CGEventSetFlags,
    kCGHIDEventTap,
)

import hands_worker

_KINDS = {"AXButton": "Button", "AXMenuButton": "Button", "AXDisclosureTriangle": "Button", "AXCheckBox": "CheckBox",
          "AXRadioButton": "RadioButton", "AXPopUpButton": "ComboBox", "AXLink": "Hyperlink", "AXTextField": "Edit",
          "AXSearchField": "Edit", "AXComboBox": "Edit", "AXTextArea": "Edit", "AXStaticText": "Text", "AXMenuItem": "MenuItem",
          "AXRow": "ListItem", "AXSlider": "Slider", "AXWindow": "Window"}
_CODES = dict(zip("asdfhgzxcv", range(10))) | {
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26,
    "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46, "ENTER": 36, "TAB": 48, "SPACE": 49,
    "BACK": 51, "ESC": 53, "F5": 96, "HOME": 115, "PAGEUP": 116, "DELETE": 117, "END": 119, "PAGEDOWN": 121, "LEFT": 123, "RIGHT": 124,
    "DOWN": 125, "UP": 126}
_FLAGS = {"SHIFT": 1 << 17, "CTRL": 1 << 18, "ALT": 1 << 19, "CMD": 1 << 20}
_MEDIA = {"VOLUME_UP": 0, "VOLUME_DOWN": 1, "VOLUME_MUTE": 7, "MEDIA_PLAY_PAUSE": 16, "MEDIA_STOP": 16, "MEDIA_NEXT_TRACK": 17,
          "MEDIA_PREV_TRACK": 18}


class PatternId:
    (ValuePattern, InvokePattern, TogglePattern, SelectionItemPattern, ExpandCollapsePattern, LegacyIAccessiblePattern,
     WindowPattern) = range(1, 8)


def _get(element, name):
    error, value = AXUIElementCopyAttributeValue(element, name, None)
    return value if not error else None


def _set(element, name, value):
    return not AXUIElementSetAttributeValue(element, name, value)


def _words(value):
    return value.strip() if isinstance(value, str) else ""


class _Value:
    def __init__(self, element):
        self._e = element
        error, can = AXUIElementIsAttributeSettable(element, "AXValue", None)
        self.IsReadOnly = bool(error) or not can

    @property
    def Value(self):
        value = _get(self._e, "AXValue")
        return "" if value is None else str(value)

    def SetValue(self, text):
        """Some apps say yes and do nothing, so it is read back; typing is the other way."""
        return _set(self._e, "AXValue", text) and self.Value == text


class _Press:
    def __init__(self, element):
        self._e = element

    def Invoke(self):
        if AXUIElementPerformAction(self._e, "AXPress"):
            raise ValueError("that didn't react")
        time.sleep(0.4)
    Toggle = Expand = DoDefaultAction = Invoke

    @property
    def ToggleState(self):
        return 1 if _get(self._e, "AXValue") else 0

    def Select(self):
        if not _set(self._e, "AXSelected", True):
            raise ValueError("that can't be picked")

    def Close(self):
        button = _get(self._e, "AXCloseButton")
        return button is not None and not AXUIElementPerformAction(button, "AXPress")


class Control:
    def __init__(self, element, pid, app=""):
        self.element, self.ProcessId, self._app = element, pid, app
        self._role = _words(_get(element, "AXRole"))

    @property
    def ControlTypeName(self):
        return _KINDS.get(self._role, "Group") + "Control"

    @property
    def Name(self):
        e = self.element
        if self._role == "AXStaticText":
            return _words(_get(e, "AXValue")) or _words(_get(e, "AXTitle"))
        name = _words(_get(e, "AXTitle")) or _words(_get(e, "AXDescription"))
        if not name:
            label = _get(e, "AXTitleUIElement")
            name = (_words(_get(label, "AXValue")) or _words(_get(label, "AXTitle"))) if label is not None else ""
        if not name and _KINDS.get(self._role) == "Edit":
            name = _words(_get(e, "AXPlaceholderValue"))
        if not name and self._role == "AXWindow":
            name = self._app
        elif not name and self._role in ("AXRow", "AXLink", "AXButton"):
            name = self._inside(e, 4)
        return name or _words(_get(e, "AXHelp"))

    def _inside(self, element, deep):
        """A row has no name of its own: the words in it are its name."""
        found = []
        for child in _get(element, "AXChildren") or ():
            if _words(_get(child, "AXRole")) == "AXStaticText":
                found.append(_words(_get(child, "AXValue")))
            elif deep:
                found.append(self._inside(child, deep - 1))
        return " ".join(f for f in found if f)[:120]

    @property
    def NativeWindowHandle(self):
        return self.element

    @property
    def IsPassword(self):
        return _get(self.element, "AXSubrole") == "AXSecureTextField"

    @property
    def IsEnabled(self):
        return _get(self.element, "AXEnabled") is not False

    @property
    def IsOffscreen(self):
        return bool(_get(self.element, "AXHidden"))

    def GetChildren(self):
        return [Control(c, self.ProcessId, self._app) for c in _get(self.element, "AXChildren") or ()]

    def GetPattern(self, wanted):
        kind = _KINDS.get(self._role)
        if wanted == PatternId.WindowPattern:
            return _Press(self.element) if kind == "Window" else None
        if wanted == PatternId.ValuePattern:
            return _Value(self.element) if kind == "Edit" else None
        if wanted == PatternId.SelectionItemPattern:
            return _Press(self.element) if kind == "ListItem" else None
        if wanted == PatternId.TogglePattern:
            return _Press(self.element) if kind == "CheckBox" else None
        if wanted == PatternId.InvokePattern:
            error, actions = AXUIElementCopyActionNames(self.element, None)
            return _Press(self.element) if not error and "AXPress" in (actions or ()) else None
        return None

    def SetFocus(self):
        return _set(self.element, "AXFocused", True)

    def SetActive(self):
        if _get(self.element, "AXMinimized"):
            _set(self.element, "AXMinimized", False)
        AXUIElementPerformAction(self.element, "AXRaise")
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(self.ProcessId)
        if app is not None:
            app.activateWithOptions_(2)                       # NSApplicationActivateIgnoringOtherApps
        _set(AXUIElementCreateApplication(self.ProcessId), "AXFrontmost", True)
        time.sleep(0.5)


class Mac:
    """Stands in for the uiautomation module."""
    PatternId = PatternId

    @staticmethod
    def _app(pid):
        element = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(element, 2.0)          # an app that hangs must not take Carmen with it
        return element

    def _windows(self):
        import os
        space = NSWorkspace.sharedWorkspace()
        front = space.frontmostApplication()
        apps = [a for a in space.runningApplications() if a.activationPolicy() == 0 and a.processIdentifier() != os.getpid()]
        apps.sort(key=lambda a: front is None or a.processIdentifier() != front.processIdentifier())
        out = []
        for a in apps:
            element = self._app(a.processIdentifier())
            _set(element, "AXManualAccessibility", True)      # Discord, Spotify and the like list nothing until asked
            out += [Control(w, a.processIdentifier(), str(a.localizedName() or "")) for w in _get(element, "AXWindows") or ()]
        return out

    def GetRootControl(self):
        mac = self

        class Root:
            def GetChildren(self):
                return mac._windows()
        return Root()

    def WalkControl(self, window, maxDepth=40):
        todo = [(c, 1) for c in reversed(window.GetChildren())]
        while todo:
            control, depth = todo.pop()
            yield control, depth
            if depth < maxDepth and control._role not in ("AXRow", "AXLink", "AXButton", "AXStaticText", "AXMenuBar"):
                todo += [(c, depth + 1) for c in reversed(control.GetChildren())]

    def GetForegroundControl(self):
        app = _get(AXUIElementCreateSystemWide(), "AXFocusedApplication")      # NSWorkspace's answer can be a moment old
        error, pid = AXUIElementGetPid(app, None) if app is not None else (1, 0)
        if error:
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            pid = front.processIdentifier() if front is not None else 0
        window = _get(self._app(pid), "AXFocusedWindow") if pid else None
        return Control(window, pid, _name(pid)) if window is not None else None

    @staticmethod
    def ControlsAreSame(a, b):
        return a.element == b.element

    @staticmethod
    def SendKeys(text, interval=0.01):
        flags = 0
        for token in hands_worker.tokens(text):
            if token in _FLAGS:
                flags |= _FLAGS[token]
                continue
            if token in _MEDIA:
                _media(_MEDIA[token])
            elif token in _CODES and (len(token) > 1 or flags):
                _stroke(_CODES[token], flags)
            else:
                _stroke(0, flags, token)
            flags = 0
            time.sleep(interval)


def _stroke(code, flags, letter=None):
    for down in (True, False):
        event = CGEventCreateKeyboardEvent(None, code, down)
        if letter is not None:
            CGEventKeyboardSetUnicodeString(event, len(letter.encode("utf-16-le")) // 2, letter)
        CGEventSetFlags(event, flags)
        CGEventPost(kCGHIDEventTap, event)
        time.sleep(0.01)


def _media(key):
    for state in (0xA, 0xB):
        event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            14, (0, 0), state << 8, 0, 0, None, 8, (key << 16) | (state << 8), -1)
        CGEventPost(kCGHIDEventTap, event.CGEvent())


def _name(pid):
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return str(app.localizedName() or "") if app is not None else ""


class Worker(hands_worker.Worker):
    def do(self, job):
        from mac_os import enforcer_mac
        if not enforcer_mac.is_accessibility_trusted(prompt=True):
            raise ValueError("the Mac hasn't allowed it: System Settings, Privacy & Security, Accessibility, switch on Carmen, then ask again")
        return super().do(job)


def worker():
    return Worker(Mac(), _name)
