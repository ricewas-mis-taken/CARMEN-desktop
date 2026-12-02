"""One rule for every floating window on a Mac, so each popup does not have to remember it.

Carmen is usually NOT the active app on a Mac (it lives in the menu bar and runs while you work in other apps).
Qt.Tool windows are NSPanels that hide themselves whenever their app is inactive, so every popup, overlay,
mini timer and tour card opened then vanished at once. Windows has no such rule.

install(app) adds an application-wide event filter that:
  - sets WA_MacAlwaysShowToolWindow on every Qt.Tool window before it is created, and
  - brings a newly shown window (dialog, popup, tool window) to the front even while Carmen is inactive,
    without stealing focus for overlays that must not take it (those set WA_ShowWithoutActivating)."""
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget

_PASSIVE_TYPES = (Qt.Popup, Qt.ToolTip, Qt.SplashScreen)

# NSWindowCollectionBehavior bits (AppKit constants, written out so this loads without AppKit in tests).
_CAN_JOIN_ALL_SPACES = 1 << 0           # shown on every Space, so a popup is there wherever you are
_MOVE_TO_ACTIVE_SPACE = 1 << 1          # a dialog opens on the Space you are on instead of pulling you to Carmen's
_FULL_SCREEN_AUXILIARY = 1 << 8         # may appear over another app's full-screen window


def _window_type(widget):
    return widget.windowFlags() & Qt.WindowType_Mask


def is_tool(widget):
    return _window_type(widget) == Qt.Tool


def wants_front(widget):
    """True for windows that should come to the front when shown: real dialogs, tool windows and popups
    the person asked for. Not menus and tooltips, not overlays that must never take focus, and not the
    main window (it has its own show logic: sign-in with --autostart must not steal focus)."""
    if not widget.isWindow() or _window_type(widget) in _PASSIVE_TYPES:
        return False
    if widget.testAttribute(Qt.WA_ShowWithoutActivating) or widget.testAttribute(Qt.WA_TransparentForMouseEvents):
        return False
    if widget.property("carmenNoFront"):
        return False
    return widget.objectName() != "MainWindow" and type(widget).__name__ != "_MainWindow"


def _ns_window(widget):
    try:
        import objc
        from ctypes import c_void_p
        view = objc.objc_object(c_void_p=c_void_p(int(widget.winId())))
        return view.window()
    except Exception:
        return None


def _set_spaces(ns, widget):
    """Which Spaces the window may appear on. Floating windows (overlay, pause popup, mini timer, tour) go on
    every Space and over full-screen apps; dialogs open on the Space you are looking at."""
    try:
        behavior = int(ns.collectionBehavior())
        if is_tool(widget):
            behavior = (behavior & ~_MOVE_TO_ACTIVE_SPACE) | _CAN_JOIN_ALL_SPACES | _FULL_SCREEN_AUXILIARY
        else:
            behavior = (behavior & ~_CAN_JOIN_ALL_SPACES) | _MOVE_TO_ACTIVE_SPACE
        ns.setCollectionBehavior_(behavior)
    except Exception:
        pass


def bring_front(widget):
    """Puts the window above other apps' windows. orderFrontRegardless works while the app is inactive and
    does not need the macOS permission to take focus; activating the app is only for windows that take typing.
    A Tool window is an NSPanel that hides when its app is inactive. Qt reads WA_MacAlwaysShowToolWindow only
    when it creates the native window, which is before an event filter can set it, so the panel itself is told
    not to hide (this is also what stops an already-open mini timer vanishing when you switch apps)."""
    ns = _ns_window(widget)
    if ns is not None:
        try:
            if is_tool(widget) and hasattr(ns, "setHidesOnDeactivate_"):
                ns.setHidesOnDeactivate_(False)
            _set_spaces(ns, widget)
            ns.orderFrontRegardless()
        except Exception:
            pass
    if widget.focusPolicy() != Qt.NoFocus or isinstance(widget, QWidget) and not is_tool(widget):
        try:
            from AppKit import NSApplication
            app = NSApplication.sharedApplication()
            if not app.isActive():
                app.activateIgnoringOtherApps_(True)
        except Exception:
            pass
        widget.raise_()
        widget.activateWindow()


def keep_panel_visible(widget):
    """For tool windows that must not take focus (overlays, confetti): stop the hiding, change nothing else."""
    ns = _ns_window(widget)
    if ns is not None and hasattr(ns, "setHidesOnDeactivate_"):
        try:
            ns.setHidesOnDeactivate_(False)
        except Exception:
            pass
        _set_spaces(ns, widget)


class _Policy(QObject):
    def eventFilter(self, obj, event):
        if not isinstance(obj, QWidget) or not obj.isWindow():
            return False
        kind = event.type()
        if kind == QEvent.Polish and is_tool(obj):
            obj.setAttribute(Qt.WA_MacAlwaysShowToolWindow, True)
        elif kind == QEvent.Show:
            if wants_front(obj):
                bring_front(obj)
            elif is_tool(obj):
                keep_panel_visible(obj)
        return False


_policy = None


def install(app):
    """Installs the rule application-wide. No-op off macOS."""
    global _policy
    if sys.platform != "darwin" or _policy is not None:
        return False
    _policy = _Policy(app)
    app.installEventFilter(_policy)
    return True
