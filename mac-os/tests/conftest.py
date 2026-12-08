"""Shared fixtures for mac_os module tests.

No pyobjc is installed on this (Windows) machine, so AppKit/Quartz/
ApplicationServices are stubbed into sys.modules before the module under
test is imported. This can only catch import errors, wrong symbol names,
and wrong control flow against the *documented* shape of these APIs -- it
cannot confirm the real frameworks behave this way. Every *_mac.py module
still needs a real first-run pass on an actual Mac before shipping (see
mac-os/README.md).
"""
import copy
import os
import sys
import types

import pytest

# So `import enforcer_mac` (etc, unqualified) and `from mac_os import
# enforcer_mac` both resolve, and so enforcer_mac.py's own repo-root imports
# (qt_gui_thread, qt_ui.enforcer_overlay, session_manager) resolve too.
_MAC_OS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REPO_ROOT = os.path.dirname(_MAC_OS_DIR)
for _p in (_MAC_OS_DIR, _REPO_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import config
import session_history
import session_manager


@pytest.fixture
def isolate_config(tmp_path, monkeypatch):
    """Duplicated from tests/conftest.py's fixture of the same name --
    mac-os/tests/ is a separate pytest rootdir-relative directory, so
    conftest.py fixtures don't cross over from tests/ to here. Keep these
    two in sync if session_manager/config's on-disk paths ever change."""
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    yield


@pytest.fixture
def isolate_state(isolate_config, tmp_path, monkeypatch):
    """Duplicated from tests/conftest.py's fixture of the same name -- see
    isolate_config's docstring above for why."""
    monkeypatch.setattr(session_manager, "STATE_PATH", str(tmp_path / "session_state.json"))
    monkeypatch.setattr(session_history, "HISTORY_PATH", str(tmp_path / "session_history.json"))

    fresh_state = {
        "isActive": False,
        "startTime": None,
        "endTime": None,
        "lockMode": "soft",
        "processBlocklist": [],
        "domainWhitelist": [],
        "violationCount": 0,
        "violationLog": [],
        "lastAcceptableProcess": None,
        "domainWhitelistAdditions": [],
        "processBlocklistExceptions": [],
        "isPaused": False,
        "pausedAt": None,
        "frozenSecondsRemaining": None,
        "source": "manual",
        "eventId": None,
        "eventTitle": None,
        "reviewProblemName": None,
        "reviewSubjectName": None,
        "reviewProblemId": None,
        "isBurnout": False,
        "sessionId": None,
        "endedSessionId": None,
        "syncUpdatedAt": None,
        "blockedBrowserProfiles": [],
        "pomodoro": None,
        "isBreak": False,
    }
    monkeypatch.setattr(session_manager, "_state", copy.deepcopy(fresh_state))
    monkeypatch.setattr(session_manager, "_open_violation_index", {"process": None, "domain": None})
    monkeypatch.setattr(session_manager, "_pending_natural_end", {"value": None})
    monkeypatch.setattr(session_manager, "_pending_phase_change", {"value": None})

    yield


class FakeAXRef:
    """Stands in for an AXUIElementRef -- either an application-level ref
    (created via AXUIElementCreateApplication) or a single window ref (one
    entry in kAXWindowsAttribute's returned list).

    rect, when set on a window-level ref, is a plain (left, top, width,
    height) tuple -- the fake kAXPositionAttribute/kAXSizeAttribute lookups
    read it back out as fake AXValueRefs (see FakeAXValue/ax_value_get_value
    below), standing in for enforcer_mac._window_rect's real
    AXValueGetValue decode."""

    def __init__(self, pid=None, minimized=False, rect=None):
        self.pid = pid
        self.minimized = minimized
        self.rect = rect


class FakePoint:
    def __init__(self, x, y):
        self.x = x
        self.y = y


class FakeSize:
    def __init__(self, width, height):
        self.width = width
        self.height = height


class FakeAXValue:
    """Stands in for the opaque AXValueRef kAXPositionAttribute/
    kAXSizeAttribute return -- real code only ever reaches its contents via
    AXValueGetValue, decoded here by matching `kind` against the requested
    kAXValueCGPointType/kAXValueCGSizeType."""

    def __init__(self, kind, data):
        self.kind = kind  # "point" or "size"
        self.data = data


class FakeRunningApp:
    def __init__(self, pid):
        self.pid = pid
        self.hidden = False
        self.hide_calls = 0
        self.unhide_calls = 0
        self.activate_calls = 0

    def processIdentifier(self):
        return self.pid

    def activationPolicy(self):
        return 0

    def localizedName(self):
        return None

    def bundleURL(self):
        return None

    def isHidden(self):
        return self.hidden

    def hide(self):
        self.hidden = True
        self.hide_calls += 1

    def unhide(self):
        self.hidden = False
        self.unhide_calls += 1

    def activateWithOptions_(self, options):
        self.activate_calls += 1


class MacWorld:
    """Everything the fake AppKit/Quartz/ApplicationServices modules read
    from and record into, exposed to tests for setup + assertions.

    apps: pid -> FakeRunningApp
    windows: pid -> [FakeAXRef, ...] (this pid's windows, for the
        Accessibility-API minimize/is-minimized calls)
    on_screen_windows: [{"kCGWindowOwnerPID": pid, "kCGWindowName": str,
        "kCGWindowLayer": int}, ...] -- CGWindowListCopyWindowInfo's return
    frontmost_pid: the pid NSWorkspace should report as frontmost, or None
    ax_trusted: bool AXIsProcessTrustedWithOptions should return
    """

    def __init__(self):
        self.apps = {}
        self.windows = {}
        self.on_screen_windows = []
        self.frontmost_pid = None
        self.ax_trusted = True

    def add_app(self, pid, minimized_windows=None, focused_window_rect=None):
        app = FakeRunningApp(pid)
        self.apps[pid] = app
        windows = [FakeAXRef(pid, m) for m in (minimized_windows or [False])]
        if windows and focused_window_rect is not None:
            windows[0].rect = focused_window_rect
        self.windows[pid] = windows
        return app


@pytest.fixture
def mac_world(monkeypatch):
    world = MacWorld()

    # --- ApplicationServices ---
    def ax_is_process_trusted_with_options(options):
        return world.ax_trusted

    def ax_ui_element_create_application(pid):
        return FakeAXRef(pid=pid)

    def ax_ui_element_copy_attribute_value(ref, attribute, _placeholder):
        if attribute == "kAXWindowsAttribute":
            windows = world.windows.get(ref.pid, [])
            return (0, list(windows))
        if attribute == "kAXMinimizedAttribute":
            return (0, bool(ref.minimized))
        if attribute == "kAXFocusedWindowAttribute":
            windows = world.windows.get(ref.pid, [])
            if not windows:
                return (1, None)
            return (0, windows[0])
        if attribute == "kAXPositionAttribute":
            if getattr(ref, "rect", None) is None:
                return (1, None)
            left, top, _width, _height = ref.rect
            return (0, FakeAXValue("point", (left, top)))
        if attribute == "kAXSizeAttribute":
            if getattr(ref, "rect", None) is None:
                return (1, None)
            _left, _top, width, height = ref.rect
            return (0, FakeAXValue("size", (width, height)))
        return (1, None)

    def ax_ui_element_set_attribute_value(ref, attribute, value):
        if attribute == "kAXMinimizedAttribute":
            ref.minimized = bool(value)
        return 0

    def ax_value_get_value(value, value_type, _placeholder):
        if value is None:
            return (False, None)
        if value.kind == "point" and value_type == "kAXValueCGPointType":
            x, y = value.data
            return (True, FakePoint(x, y))
        if value.kind == "size" and value_type == "kAXValueCGSizeType":
            width, height = value.data
            return (True, FakeSize(width, height))
        return (False, None)

    application_services = types.ModuleType("ApplicationServices")
    application_services.AXIsProcessTrustedWithOptions = ax_is_process_trusted_with_options
    application_services.AXUIElementCreateApplication = ax_ui_element_create_application
    application_services.AXUIElementCopyAttributeValue = ax_ui_element_copy_attribute_value
    application_services.AXUIElementSetAttributeValue = ax_ui_element_set_attribute_value
    application_services.AXValueGetValue = ax_value_get_value
    application_services.AXUIElementPerformAction = lambda element, action: 0
    application_services.kAXWindowsAttribute = "kAXWindowsAttribute"
    application_services.kAXMinimizedAttribute = "kAXMinimizedAttribute"
    application_services.kAXTitleAttribute = "kAXTitleAttribute"
    application_services.kAXFocusedWindowAttribute = "kAXFocusedWindowAttribute"
    application_services.kAXPositionAttribute = "kAXPositionAttribute"
    application_services.kAXSizeAttribute = "kAXSizeAttribute"
    application_services.kAXValueCGPointType = "kAXValueCGPointType"
    application_services.kAXValueCGSizeType = "kAXValueCGSizeType"

    # --- AppKit ---
    class FakeNSRunningApplication:
        @staticmethod
        def runningApplicationWithProcessIdentifier_(pid):
            return world.apps.get(pid)

    class FakeFrontmostApp:
        def __init__(self, pid):
            self._pid = pid

        def processIdentifier(self):
            return self._pid

    class FakeNSWorkspace:
        @staticmethod
        def sharedWorkspace():
            return FakeNSWorkspace()

        def runningApplications(self):
            return list(world.apps.values())

        def frontmostApplication(self):
            if world.frontmost_pid is None:
                return None
            return FakeFrontmostApp(world.frontmost_pid)

    appkit = types.ModuleType("AppKit")
    appkit.NSRunningApplication = FakeNSRunningApplication
    appkit.NSWorkspace = FakeNSWorkspace
    appkit.NSApplicationActivateIgnoringOtherApps = 1

    # --- Quartz ---
    def cg_window_list_copy_window_info(options, window_id):
        return list(world.on_screen_windows)

    quartz = types.ModuleType("Quartz")
    quartz.CGWindowListCopyWindowInfo = cg_window_list_copy_window_info
    quartz.kCGWindowListOptionOnScreenOnly = 1
    quartz.kCGNullWindowID = 0

    monkeypatch.setitem(sys.modules, "ApplicationServices", application_services)
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)

    # Every *_mac module must be imported (or re-imported) only after the
    # stubs above are installed -- see each test file's own import dance.
    for name in ("enforcer_mac", "window_tracker_mac"):
        sys.modules.pop(name, None)
        sys.modules.pop(f"mac_os.{name}", None)

    yield world
