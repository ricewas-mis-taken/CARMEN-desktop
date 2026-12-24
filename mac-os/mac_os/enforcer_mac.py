"""macOS soft/hard lock enforcement actions -- Accessibility-API equivalent
of enforcer.py's win32/DWM implementation.

Every mechanism here requires Accessibility permission (System Settings ->
Privacy & Security -> Accessibility). is_accessibility_trusted() backs
main.py's _check_accessibility_trust(), called once at startup: it re-checks
trust on every launch (the user can revoke it later in System Settings) and
shows a persistent QMessageBox warning (with a button straight to System
Settings) if not granted. That's the weaker of the two options PORT_SPEC.md
allows -- it does not block session-start outright, which would mean also
gating qt_ui/focus_tab.py's "Start Focus Session" button; still open work,
tracked in PORT_SPEC.md.

Window identity: there is no macOS "hwnd". Every function below that takes
or returns a window handle actually takes/returns a pid -- see
window_tracker_mac.get_active_window's docstring for why that's a safe
stand-in for every current caller.
"""
import os
import threading
import time

import psutil
from AppKit import NSRunningApplication, NSWorkspace, NSApplicationActivateIgnoringOtherApps
from ApplicationServices import (
    AXIsProcessTrustedWithOptions,
    AXUIElementCopyAttributeValue,
    AXUIElementCreateApplication,
    AXUIElementPerformAction,
    AXUIElementSetAttributeValue,
    AXValueGetValue,
    kAXFocusedWindowAttribute,
    kAXMinimizedAttribute,
    kAXPositionAttribute,
    kAXSizeAttribute,
    kAXValueCGPointType,
    kAXValueCGSizeType,
    kAXWindowsAttribute,
)
from Quartz import (
    CGWindowListCopyWindowInfo,
    kCGNullWindowID,
    kCGWindowListOptionOnScreenOnly,
)

from mac_os import browser_profiles_mac
import process_aliases
import qt_gui_thread
import qt_ui.enforcer_overlay as enforcer_overlay
import session_manager

_AX_TRUSTED_PROMPT_OPTION = "AXTrustedCheckOptionPrompt"


def is_accessibility_trusted(prompt=False):
    """True if this process currently has Accessibility permission. Pass
    prompt=True to have macOS pop its own system permission dialog the first
    time this is called if not already granted (see
    AXIsProcessTrustedWithOptions's docs) -- the onboarding flow should call
    this with prompt=True once, then re-check with prompt=False on every
    subsequent launch (the user can revoke it later in System Settings, so a
    stale "trusted" assumption must never be cached across launches)."""
    try:
        return bool(AXIsProcessTrustedWithOptions({_AX_TRUSTED_PROMPT_OPTION: prompt}))
    except Exception:
        return False


# Every pid currently hidden via _hide_app(pid, True) -- restore_all_taskbar_previews()
# (called on every session end, see session_manager.py) walks this to undo
# every one, not just whichever single process restore_window_for_process's
# mid-session "Unblock" flow happens to target -- same reasoning as
# enforcer.py's _hidden_hwnds on Windows.
_hidden_pids = set()
_hidden_pids_lock = threading.Lock()

# An app that un-hides itself (Electron apps do, on launch and on activation) is hidden
# again at once, but only the first time in this many seconds counts as a new catch --
# otherwise every re-hide re-raised a violation and a popup, which looked like a loop.
QUIET_REHIDE_SECONDS = 8
_last_caught = {}


def _minimize_all_windows(pid):
    """Minimizes every window belonging to pid via the Accessibility API.
    Returns True if the call could even attempt it (an AX-trusted process
    exists at that pid with a readable window list), False otherwise -- the
    caller uses this the same way enforcer.py's ShowWindow try/except does,
    to decide whether to also count this as "actually handled" for dedupe
    purposes."""
    try:
        app_ref = AXUIElementCreateApplication(pid)
        err, windows = AXUIElementCopyAttributeValue(app_ref, kAXWindowsAttribute, None)
        if err or not windows:
            return False
        for w in windows:
            AXUIElementSetAttributeValue(w, kAXMinimizedAttribute, True)
        return True
    except Exception:
        return False


def _all_windows_minimized(pid):
    """True if pid has no windows, or every one of its windows already
    reads kAXMinimizedAttribute == True -- the macOS equivalent of
    enforcer.py's win32gui.IsIconic(hwnd) check in sweep_minimize_blocked_windows,
    used the same way: to avoid re-issuing a minimize (and double-counting
    in the returned list) for a window that's already down."""
    try:
        app_ref = AXUIElementCreateApplication(pid)
        err, windows = AXUIElementCopyAttributeValue(app_ref, kAXWindowsAttribute, None)
        if err or not windows:
            return True
        for w in windows:
            err2, is_minimized = AXUIElementCopyAttributeValue(w, kAXMinimizedAttribute, None)
            if err2 or not is_minimized:
                return False
        return True
    except Exception:
        return False


def _window_rect(pid):
    """(left, top, width, height) for pid's currently focused window, or
    None if it can't be determined -- macOS equivalent of enforcer.py's
    Windows _window_rect (win32gui.GetWindowRect), used only by
    soft_lock_warning's blackout-rect cover.

    Reads kAXFocusedWindowAttribute (rather than iterating every window off
    kAXWindowsAttribute, like _minimize_all_windows/_all_windows_minimized
    do) since soft_lock_warning is only ever called with the window that was
    just detected as the active/foreground one -- the app's own idea of
    "focused window" is the right one to cover, not an arbitrary window of
    that pid. Position/size come back as opaque AXValueRefs that need
    AXValueGetValue to decode into a CGPoint/CGSize -- unverified against
    real pyobjc (no Mac available while writing this), but every symbol
    here is a documented, stable part of the Accessibility API.

    Never raises; any failure (no Accessibility permission, no focused
    window, unexpected return shape) means no cover at all, same as
    enforcer.py's own Windows version deliberately doesn't fall back to a
    full-screen cover when it can't get a rect (see hard_lock_redirect's
    "no blackout at all" case).

    UNVERIFIED coordinate-space caveat (no Mac available to check this):
    kAXPositionAttribute reports top-left-origin points in the global
    display coordinate space, and the caller (qt_ui/enforcer_overlay.py's
    _BlackoutOverlay, via a plain Qt setGeometry-style call) is assumed to
    interpret (left, top, width, height) the same way. That should hold on
    a single-display, 1.0-scale-factor Mac, but AX's global space and Qt's
    own coordinate space are NOT guaranteed to agree across multiple
    displays (AX's origin follows the *primary* display, which may not be
    display (0,0) in a multi-monitor arrangement) or Retina backing-scale
    factors (points vs. pixels). If this is ever wrong on a real Mac, the
    symptom will be a blackout rectangle that's offset or the wrong size,
    not a crash -- see PORT_SPEC.md's punch list."""
    try:
        app_ref = AXUIElementCreateApplication(pid)
        err, window = AXUIElementCopyAttributeValue(app_ref, kAXFocusedWindowAttribute, None)
        if err or window is None:
            return None

        err_pos, pos_value = AXUIElementCopyAttributeValue(window, kAXPositionAttribute, None)
        if err_pos or pos_value is None:
            return None
        err_size, size_value = AXUIElementCopyAttributeValue(window, kAXSizeAttribute, None)
        if err_size or size_value is None:
            return None

        ok_pos, point = AXValueGetValue(pos_value, kAXValueCGPointType, None)
        ok_size, size = AXValueGetValue(size_value, kAXValueCGSizeType, None)
        if not ok_pos or not ok_size or point is None or size is None:
            return None

        left, top, width, height = int(point.x), int(point.y), int(size.width), int(size.height)
        if width <= 0 or height <= 0:
            return None
        return (left, top, width, height)
    except Exception:
        return None


def _hide_app(pid, hide):
    """NSRunningApplication.hide()/unhide() -- removes (or restores) every
    window of pid's app from the screen, Mission Control, and Cmd+Tab's
    window previews. This is macOS's closest-parity replacement for
    Windows' DWMWA_DISALLOW_PEEK/DWMWA_FORCE_ICONIC_REPRESENTATION taskbar
    hover-preview suppression -- and strictly stronger, since it hides
    every window of the app, not just the one that was blocked (see
    PORT_SPEC.md's Subsystem 2 "closest-parity" section). Used in addition
    to (not instead of) the per-window minimize above, so behavior degrades
    gracefully if hide() ever fails for some app."""
    with _hidden_pids_lock:
        if hide:
            _hidden_pids.add(pid)
        else:
            _hidden_pids.discard(pid)
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return
        if hide:
            app.hide()
        else:
            app.unhide()
    except Exception:
        pass


def restore_all_taskbar_previews():
    """Reverts _hide_app for every pid hidden this session -- called on
    every session end (see session_manager.py's end_session() and
    pop_pending_natural_end()), independent of whether any of them were
    individually unblocked first. Same role as enforcer.py's
    restore_all_taskbar_previews() on Windows."""
    with _hidden_pids_lock:
        pids = list(_hidden_pids)
    for pid in pids:
        _hide_app(pid, False)


def _process_name_for(pid):
    try:
        return psutil.Process(pid).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
        return None


def get_window_aumi(window_id):
    """window_id is a pid. The AppUserModelID-equivalent of that app's focused
    window: for Chrome/Edge, the same string Windows would report for the
    profile (see browser_profiles_mac), else None."""
    process_name = _process_name_for(window_id)
    if not browser_profiles_mac.is_profile_browser(process_name):
        return None
    title = browser_profiles_mac.window_title_for(window_id)
    return browser_profiles_mac.aumi_for_title(process_name, title)


def list_known_profile_aumis(process_name):
    return browser_profiles_mac.list_known_aumis(process_name)


def describe_browser_profile_aumi(process_name, aumi):
    return browser_profiles_mac.describe_aumi(process_name, aumi)


def _name_candidates(pid, process_name):
    """Every name this app goes by: executable name, display name, and the
    .app folder name. A block list written on Windows ("Ollama App.exe",
    "Steam.exe") rarely matches the macOS executable ("steam_osx") but often
    matches what the app is called in the Dock."""
    names = [process_name] if process_name else []
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            if app.localizedName():
                names.append(str(app.localizedName()))
            url = app.bundleURL()
            if url is not None:
                base = os.path.basename(str(url.path()).rstrip("/"))
                if base.endswith(".app"):
                    names.append(base[: -len(".app")])
    except Exception:
        pass
    seen, out = set(), []
    for n in names:
        if n and n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    return out


def _process_is_blocked(pid, process_name):
    return any(session_manager.is_blocked(n) for n in _name_candidates(pid, process_name))


def is_blocked_window(process_name, window_id):
    """window_id is a pid. session_manager.is_blocked()'s process-name check,
    OR -- for Chrome/Edge, where every profile shares one process -- the
    focused window belonging to a blocked profile. Same contract as
    enforcer.is_blocked_window on Windows."""
    if _process_is_blocked(window_id, process_name):
        return True
    if browser_profiles_mac.is_profile_browser(process_name):
        aumi = get_window_aumi(window_id)
        if aumi and session_manager.is_blocked_browser_profile(aumi):
            return True
    return False


def _hide_for_blocked_profile(pid, process_name):
    """Cmd+H for a browser that is showing a blocked profile (never the yellow minimize button, whose
    animation is slow). Hiding takes the whole browser, because macOS cannot hide one window. So when another
    profile also has a window open, that one is brought to the front first: opening the browser again lands
    there instead of bouncing straight back out. With only an allowed profile in front, a blocked window behind
    it, only the blocked windows are minimized. Returns 1 if something was newly taken away, else 0."""
    profiles = browser_profiles_mac.read_profiles(process_name)
    blocked, allowed = [], []
    for window, title in browser_profiles_mac.window_title_for(pid, focused_only=False):
        aumi = browser_profiles_mac.aumi_for_title(process_name, title, profiles)
        is_blocked = bool(aumi) and session_manager.is_blocked_browser_profile(aumi)
        (blocked if is_blocked else allowed).append((window, title))
    if not blocked:
        return 0
    if allowed:
        focused = browser_profiles_mac.window_title_for(pid)
        if focused not in [title for _, title in blocked]:
            # An allowed profile is in front, so the browser must stay. A blocked window behind or beside it
            # can only be taken away on its own, and the one way macOS offers for a single window is minimize.
            return _minimize_windows([window for window, _ in blocked])
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None and app.isHidden():
            return 0
    except Exception:
        pass
    if allowed:
        try:
            window = allowed[0][0]
            AXUIElementSetAttributeValue(window, "AXMain", True)
            AXUIElementPerformAction(window, "AXRaise")
        except Exception:
            pass
    _hide_app(pid, True)
    return 1


def _minimize_windows(windows):
    """Minimizes these windows if they are not already. Returns 1 if any was newly minimized."""
    count = 0
    for window in windows:
        try:
            err, minimized = AXUIElementCopyAttributeValue(window, kAXMinimizedAttribute, None)
            if not err and minimized:
                continue
            AXUIElementSetAttributeValue(window, kAXMinimizedAttribute, True)
            count = 1
        except Exception:
            continue
    return count


def needs_fast_poll(process_name):
    """Switching Chrome profiles is not an app switch, so only then is quick polling worth its battery."""
    if not process_name or not browser_profiles_mac.is_profile_browser(process_name):
        return False
    return bool(session_manager.get_status().get("blockedBrowserProfiles")
                or session_manager._state.get("blockedBrowserProfiles"))


def rehide_blocked(process_name, pid):
    """Hides a blocked app that was brought straight back, between full redirects: no popup, no refocus."""
    if not process_name or session_manager.is_exempt(process_name, pid):
        return
    if _process_is_blocked(pid, process_name):
        _hide_app(pid, True)
    elif browser_profiles_mac.is_profile_browser(process_name) and is_blocked_window(process_name, pid):
        _hide_for_blocked_profile(pid, process_name)


def _find_pid_by_process_name(process_name):
    """macOS equivalent of enforcer._find_window_by_process_name -- returns
    a pid rather than a window handle, since activation/restoration both
    happen at the whole-app level here (NSRunningApplication), not a
    specific window."""
    if not process_name:
        return None
    try:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                if (proc.info.get("name") or "").lower() == process_name.lower():
                    return proc.info["pid"]
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception:
        pass
    return None


def _find_pid_by_app_name(name):
    """The pid of the running app whose names (executable, localized name, .app folder) match `name`
    as the same program, so "Discord.exe" finds "Discord"."""
    if not name:
        return None
    try:
        for app in NSWorkspace.sharedWorkspace().runningApplications():
            if app.activationPolicy() != 0:
                continue
            pid = app.processIdentifier()
            for candidate in _name_candidates(pid, _process_name_for(pid)):
                if process_aliases.same_process(candidate, name):
                    return pid
    except Exception:
        pass
    return None


def _activate(pid):
    try:
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
    except Exception:
        pass


def _frontmost_app():
    """Returns (pid, process_name) for the current frontmost app, or
    (None, None) on any failure."""
    try:
        active_app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if active_app is None:
            return None, None
        pid = active_app.processIdentifier()
        try:
            process_name = psutil.Process(pid).name()
        except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
            process_name = None
        return pid, process_name
    except Exception:
        return None, None


def soft_lock_warning(offending_process_name=None, hwnd=None):
    """hwnd is a pid, per this module's convention (see module docstring).
    Covers just the offending window's own on-screen rectangle in black for
    the warning's duration, via _window_rect's Accessibility-API lookup --
    same intent as enforcer.py's Windows soft lock (win32gui.GetWindowRect),
    just a different mechanism. No hwnd (or a lookup that fails for any
    reason) means no cover at all, same as enforcer.py's own "no full-screen
    fallback" behavior."""
    status = session_manager.get_status()
    if status.get("source") == "review":
        message = f"Finish {status.get('reviewProblemName') or 'this review'} first"
    else:
        last_ok = status["lastAcceptableProcess"] or "your focus app"
        message = f"You're off track — back to {last_ok}?"
    blackout_rect = _window_rect(hwnd) if hwnd else None
    _show_lock_overlay(
        message,
        duration_ms=5000,
        offending_process_name=offending_process_name,
        blackout_rect=blackout_rect,
    )


def hard_lock_redirect(offending_process_name=None):
    """Minimizes every window of the current frontmost app (if it's
    blocked, not exempt) and hides it from Mission Control/Cmd+Tab preview,
    then activates the last-acceptable (non-blocklisted) app.

    Re-checks the frontmost app right before acting, same reasoning as
    enforcer.hard_lock_redirect's own comment: the frontmost app can change
    between the polling tick that detected this violation and this call
    actually running."""
    frontmost_pid, frontmost_process = _frontmost_app()

    acted = False
    if (
        frontmost_pid is not None
        and not session_manager.is_exempt(frontmost_process, frontmost_pid)
        and frontmost_process
        and is_blocked_window(frontmost_process, frontmost_pid)
    ):
        acted = True
        if _process_is_blocked(frontmost_pid, frontmost_process):
            _hide_app(frontmost_pid, True)
        else:
            _hide_for_blocked_profile(frontmost_pid, frontmost_process)

    last_acceptable = session_manager.get_last_acceptable_process()
    target_pid = _find_pid_by_process_name(last_acceptable) if last_acceptable else None
    # Only take the user back to their focus app when the blocked app was really what they were in.
    # If they had already moved on to something else by the time this ran, leave them there: pulling
    # them back made it impossible to click or open any other app for a while.
    if target_pid and acted:
        _activate(target_pid)
    if not acted:
        return

    label = offending_process_name or frontmost_process or "that app"
    status = session_manager.get_status()
    if status.get("source") == "review":
        message = f"Finish {status.get('reviewProblemName') or 'this review'} first"
    else:
        back_to = last_acceptable or "your focus app"
        message = f"Redirected from {label} — back to {back_to}."
    _show_lock_overlay(
        message,
        duration_ms=3000,
        offending_process_name=label if label != "that app" else None,
    )


def sweep_minimize_blocked_windows():
    """Minimizes every on-screen window belonging to a blocklisted process --
    not just whichever app happens to be frontmost. Same role as
    enforcer.sweep_minimize_blocked_windows() on Windows: catches a
    blocklisted app that's open in the background without ever becoming the
    frontmost app.

    Returns [(process_name, pid), ...] for every pid actually minimized this
    call (i.e. the ones that weren't already fully minimized) -- pid stands
    in for hwnd here (see module docstring); window_tracker.run_polling_loop
    only ever uses this value as an opaque dedupe-dict key / equality check,
    never a real window handle, so it's a safe drop-in."""
    minimized = []
    try:
        apps = [
            (a.processIdentifier(), a)
            for a in NSWorkspace.sharedWorkspace().runningApplications()
            if a.activationPolicy() == 0
        ]
    except Exception:
        return minimized

    # Walks every regular running app rather than the on-screen window list:
    # that list leaves out windows on other Spaces and full-screen windows,
    # which is exactly where a blocked app can sit untouched.
    for pid, app in apps:
        process_name = _process_name_for(pid)
        if not process_name or session_manager.is_exempt(process_name, pid):
            continue
        if (
            not _process_is_blocked(pid, process_name)
            and browser_profiles_mac.is_profile_browser(process_name)
        ):
            if _hide_for_blocked_profile(pid, process_name):
                minimized.append((process_name, pid))
            continue
        if not is_blocked_window(process_name, pid):
            continue

        # Cmd+H (NSRunningApplication.hide), not the yellow minimize button.
        # Idempotent -- safe to reapply every tick; only a transition from
        # visible to hidden counts as newly swept.
        try:
            was_hidden = bool(app.isHidden())
        except Exception:
            was_hidden = False
        _hide_app(pid, True)
        if not was_hidden:
            now = time.time()
            if now - _last_caught.get(pid, 0.0) >= QUIET_REHIDE_SECONDS:
                minimized.append((process_name, pid))
            _last_caught[pid] = now

    return minimized


def show_blocked_notice(process_name):
    """Same role as enforcer.show_blocked_notice on Windows: shows the lock
    overlay for a window sweep_minimize_blocked_windows() just caught,
    without redirecting whatever's actually frontmost right now."""
    status = session_manager.get_status()
    if status.get("source") == "review":
        message = f"Finish {status.get('reviewProblemName') or 'this review'} first"
    else:
        message = f"{process_name} is blocked and was minimized."
    _show_lock_overlay(message, duration_ms=5000, offending_process_name=process_name)


def restore_window_for_process(process_name):
    """Un-hides and activates process_name's app, if it's running --
    same role as enforcer.restore_window_for_process on Windows, called
    right after a mid-session unblock."""
    pid = _find_pid_by_process_name(process_name) or _find_pid_by_app_name(process_name)
    if not pid:
        return
    _hide_app(pid, False)          # un-hide first, then bring it forward
    _activate(pid)


def _show_lock_overlay(message, duration_ms, offending_process_name=None, blackout_rect=None):
    """Same Qt overlay mechanism as enforcer.py's Windows _show_lock_overlay --
    qt_ui/enforcer_overlay.py has no win32 dependency of its own, so this is
    a thin, deliberately duplicated wrapper rather than a shared import from
    enforcer.py (which is guarded behind a platform check that would make
    importing anything from it on macOS fragile)."""
    qt_gui_thread.run_on_gui_thread(
        lambda: enforcer_overlay.build_overlay(
            message, duration_ms, offending_process_name, blackout_rect=blackout_rect
        )
    )
