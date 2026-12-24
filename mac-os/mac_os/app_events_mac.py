"""Hard lock reacts the moment a blocked app is opened, switched to or unhidden.

macOS announces those events, so nothing has to be polled and an idle Mac costs nothing. The polling loop in
window_tracker stays as the safety net (and for switching between Chrome profiles, which is not an app switch)."""
import logging
import threading

import objc
from AppKit import NSWorkspace
from Foundation import NSObject

import enforcer
import session_manager
from mac_os import enforcer_mac

logger = logging.getLogger(__name__)

ACTIVATED = "NSWorkspaceDidActivateApplicationNotification"
LAUNCHED = "NSWorkspaceDidLaunchApplicationNotification"
UNHIDDEN = "NSWorkspaceDidUnhideApplicationNotification"
# A starting app can show its window after the first hide, so look again shortly.
RECHECK_SECONDS = (0.25, 0.8)


def enforce(pid):
    """Applies the running hard lock to one app. True if it was blocked and dealt with."""
    status = session_manager.get_status()
    if (not status.get("isActive") or status.get("isPaused") or status.get("isBreak")
            or status.get("lockMode") != "hard"):
        return False
    name = enforcer_mac._process_name_for(pid)
    if not name or session_manager.is_exempt(name, pid) or not enforcer_mac.is_blocked_window(name, pid):
        return False
    if session_manager.in_enforcement_grace():
        enforcer_mac.rehide_blocked(name, pid)          # already open as the session began: tidy, no violation
        return True
    enforcer.record_violation_deduped(name)
    enforcer_mac.hard_lock_redirect(name)
    enforcer_mac.rehide_blocked(name, pid)              # also when it was not frontmost (just launched)
    return True


def _safe_enforce(pid):
    try:
        enforce(pid)
    except Exception:
        logger.exception("instant hard lock failed")


def handle(pid, event):
    """Called on the main thread; the work runs off it so the interface never waits."""
    threading.Thread(target=_safe_enforce, args=(pid,), daemon=True).start()
    if event != ACTIVATED:
        for delay in RECHECK_SECONDS:
            timer = threading.Timer(delay, _safe_enforce, args=(pid,))
            timer.daemon = True
            timer.start()


class _Observer(NSObject):
    def appEvent_(self, note):
        try:
            app = note.userInfo()["NSWorkspaceApplicationKey"]
            handle(int(app.processIdentifier()), str(note.name()))
        except Exception:
            logger.exception("app event ignored")


_observer = None


def install():
    """Starts listening. Call once, on the main thread."""
    global _observer
    if _observer is not None:
        return False
    _observer = _Observer.alloc().init()
    center = NSWorkspace.sharedWorkspace().notificationCenter()
    for name in (ACTIVATED, LAUNCHED, UNHIDDEN):
        center.addObserver_selector_name_object_(_observer, objc.selector(_observer.appEvent_, signature=b"v@:@"), name, None)
    return True
