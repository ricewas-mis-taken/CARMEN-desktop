"""Soft/hard lock enforcement actions."""
import sys
import threading
import time

import session_manager

if sys.platform == "darwin":
    import os as _os
    _mac_os_dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "mac-os")
    if _mac_os_dir not in sys.path:
        sys.path.insert(0, _mac_os_dir)
    from mac_os import enforcer_mac as _mac

    is_accessibility_trusted = _mac.is_accessibility_trusted
    is_blocked_window = _mac.is_blocked_window
    soft_lock_warning = _mac.soft_lock_warning
    hard_lock_redirect = _mac.hard_lock_redirect
    sweep_minimize_blocked_windows = _mac.sweep_minimize_blocked_windows
    rehide_blocked = _mac.rehide_blocked
    needs_fast_poll = _mac.needs_fast_poll
    show_blocked_notice = _mac.show_blocked_notice
    restore_window_for_process = _mac.restore_window_for_process
    restore_all_taskbar_previews = _mac.restore_all_taskbar_previews
    get_window_aumi = _mac.get_window_aumi
    list_known_profile_aumis = _mac.list_known_profile_aumis
    describe_browser_profile_aumi = _mac.describe_browser_profile_aumi
    # run_instant_reminimize_watcher is intentionally not bound here -- it's
    # a Windows-only WinEvent-hook mechanism (see below); main.py never
    # starts that thread on darwin, so there's no macOS equivalent to wire up.
else:
    import ctypes
    import json
    import os
    import random
    from ctypes import wintypes

    import psutil
    import win32con
    import win32gui
    import win32process

    import qt_gui_thread
    import qt_ui.enforcer_overlay as enforcer_overlay

    # Two separate, undocumented-in-win32con DWM window attributes (dwmapi.h),
    # set via raw ctypes -- minimizing a blocked window alone doesn't stop it
    # from being seen. Windows offers two different hover-preview surfaces for
    # a taskbar button, and both need suppressing:
    #
    #   - DWMWA_DISALLOW_PEEK (11) stops the FULL "Peek" reveal -- hovering the
    #     enlarged thumbnail (in the taskbar strip or Alt+Tab) making the real
    #     window fully visible on the desktop without un-minimizing/focusing it.
    #     (An earlier version used 12 here -- DWMWA_EXCLUDED_FROM_PEEK, an
    #     unrelated attribute -- which silently did nothing useful instead of
    #     erroring, so this half of the cheese kept working.)
    #   - DWMWA_FORCE_ICONIC_REPRESENTATION (7) stops the SMALL live thumbnail
    #     shown the instant you hover the taskbar icon itself, before Peek is
    #     even invoked -- DISALLOW_PEEK alone does not touch this; it's a
    #     separate mechanism. The blocked app is never told to supply a custom
    #     thumbnail bitmap (that would need code running inside its own
    #     process), so DWM just falls back to a plain static icon instead.
    #
    # Together, a minimized blocked window is only ever seen as a plain static
    # taskbar icon -- no live content at any hover stage -- the same "cheese"
    # risk the browser extension's own click-and-hold block guards against on
    # the extension side.
    _DWMWA_FORCE_ICONIC_REPRESENTATION = 7
    _DWMWA_DISALLOW_PEEK = 11

    # Every hwnd currently hidden via _hide_taskbar_preview(hwnd, True) --
    # restore_all_taskbar_previews() (called whenever a session ends, see
    # session_manager.py) walks this to undo every one of them, not just
    # whichever single window restore_window_for_process's mid-session
    # "Unblock" flow happens to target. Without this, a window hard lock hid
    # from Alt+Tab/taskbar preview during the session stayed that way forever
    # once the session ended normally -- restore_window_for_process only ever
    # ran for an explicit Unblock click, never for a plain session end.
    _hidden_hwnds = set()
    # Guards _hidden_hwnds -- it's mutated from both window_tracker's polling
    # thread (sweep_minimize_blocked_windows, hard_lock_redirect) and the Qt main
    # thread (restore_window_for_process, on an "Unblock" click).
    _hidden_hwnds_lock = threading.Lock()


    def _hide_taskbar_preview(hwnd, hide):
        with _hidden_hwnds_lock:
            if hide:
                _hidden_hwnds.add(hwnd)
            else:
                _hidden_hwnds.discard(hwnd)
        for attribute in (_DWMWA_FORCE_ICONIC_REPRESENTATION, _DWMWA_DISALLOW_PEEK):
            try:
                value = ctypes.c_int(1 if hide else 0)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
                )
            except Exception:
                pass


    def restore_all_taskbar_previews():
        """Reverts _hide_taskbar_preview for every window hidden this session --
        called on every session end (see session_manager.py's end_session() and
        pop_pending_natural_end()), independent of whether any of them were
        individually unblocked first. Safe to call with stale/closed hwnds
        still in _hidden_hwnds -- _hide_taskbar_preview's own try/except already
        swallows a DWM call against a hwnd that no longer exists."""
        with _hidden_hwnds_lock:
            hwnds = list(_hidden_hwnds)
        for hwnd in hwnds:
            _hide_taskbar_preview(hwnd, False)


    def _hidden_hwnd_process_name(hwnd):
        """Process name owning a hidden hwnd, or None if the window is gone or
        can't be read (in which case there is nothing left to un-hide)."""
        try:
            if not win32gui.IsWindow(hwnd):
                return None
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            return psutil.Process(pid).name()
        except Exception:
            return None


    def _unhide_windows_of_process(process_name):
        """Reverts _hide_taskbar_preview for EVERY remembered window of
        process_name, visible or not. The unblock flow used to un-hide only
        whichever single window _find_window_by_process_name happened to pick
        (the first visible, titled one) -- an app with several top-level windows
        or one hidden to the tray (Discord, other Electron apps) could keep
        DWMWA_FORCE_ICONIC_REPRESENTATION on the window hard lock actually
        minimized, so after the unblock clicking its taskbar/tray icon never
        brought it back and it had to be force-quit."""
        with _hidden_hwnds_lock:
            hwnds = list(_hidden_hwnds)
        for hwnd in hwnds:
            name = _hidden_hwnd_process_name(hwnd)
            if name is None:
                _hide_taskbar_preview(hwnd, False)  # window is gone: forget it
            elif name.lower() == process_name.lower():
                _hide_taskbar_preview(hwnd, False)


    def _release_windows_no_longer_blocked():
        """Self-healing pass, run on every sweep: any remembered hidden window
        whose process is no longer blocked (unblocked through ANY path -- the
        Unblock button, the picker, a mid-session blocklist edit from the API
        or extension) gets its taskbar-preview hiding reverted, so nothing
        stays stuck iconic until the session ends."""
        with _hidden_hwnds_lock:
            hwnds = list(_hidden_hwnds)
        for hwnd in hwnds:
            name = _hidden_hwnd_process_name(hwnd)
            if name is None or not is_blocked_window(name, hwnd):
                _hide_taskbar_preview(hwnd, False)


    # --- Per-window AppUserModelID (for blocking one Chrome/Edge profile) ---
    #
    # Chrome/Edge run every open profile as ONE OS process (a second
    # `chrome.exe --profile-directory=X` launch hands off to the existing
    # process over an IPC pipe and exits immediately) -- confirmed empirically
    # on this machine: two profile windows, same PID. That means
    # session_manager.is_blocked()'s plain process-name check can never tell one
    # profile's windows apart from another's. What Windows itself uses to let
    # the user pin separate taskbar icons per profile is each top-level browser
    # window's own AppUserModelID (AUMI), set individually via IPropertyStore --
    # NOT the process-wide SetCurrentProcessExplicitAppUserModelID, which
    # couldn't differ per window on a shared process anyway. This section reads
    # that per-window AUMI via SHGetPropertyStoreForWindow, the same mechanism
    # Explorer itself uses for taskbar grouping.
    _ole32 = ctypes.windll.ole32
    _shell32 = ctypes.windll.shell32


    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_uint8 * 8),
        ]


    def _guid(text):
        guid = _GUID()
        ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(guid))
        return guid


    class _PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]


    class _PROPVARIANT(ctypes.Structure):
        # Only ever read as VT_LPWSTR here -- 16 bytes of generic union storage
        # is plenty for that one pointer-sized arm, without modeling every real
        # PROPVARIANT arm (CY, FILETIME, CLIPDATA, ...) this code never touches.
        _fields_ = [
            ("vt", ctypes.c_uint16),
            ("wReserved1", ctypes.c_uint16),
            ("wReserved2", ctypes.c_uint16),
            ("wReserved3", ctypes.c_uint16),
            ("data", ctypes.c_uint64 * 2),
        ]


    _PKEY_AppUserModel_ID = _PROPERTYKEY(_guid("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"), 5)
    _IID_IPropertyStore = _guid("{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}")
    _VT_LPWSTR = 31

    _shell32.SHGetPropertyStoreForWindow.argtypes = [
        wintypes.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)
    ]
    _shell32.SHGetPropertyStoreForWindow.restype = wintypes.LONG
    _ole32.PropVariantClear.argtypes = [ctypes.c_void_p]
    _ole32.PropVariantClear.restype = wintypes.LONG

    _GetValueProto = ctypes.WINFUNCTYPE(
        wintypes.LONG, ctypes.c_void_p, ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)
    )
    _ReleaseProto = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


    def get_window_aumi(hwnd):
        """The AppUserModelID hwnd's owner set on this specific window, or None
        if it doesn't have one / the lookup fails for any reason. This is raw
        COM vtable interop (SHGetPropertyStoreForWindow -> IPropertyStore ->
        GetValue(PKEY_AppUserModel_ID)) -- more failure-prone than anything else
        in this file, so every step is guarded and a failure here must never be
        allowed to propagate into the enforcement loop that calls it every
        tick."""
        pps = ctypes.c_void_p()
        try:
            # SHGetPropertyStoreForWindow silently fails (a COM "not
            # initialized" HRESULT, not a raised exception -- caught below as
            # hr != 0 either way) unless COM is initialized on the calling
            # thread. This is called from window_tracker's polling thread, Qt's
            # main thread, and Flask worker threads, none of which are
            # guaranteed to have done that themselves. CoInitialize is a no-op
            # (returns S_FALSE, not an error) if this thread already has COM
            # initialized, so it's safe to call unconditionally on every lookup.
            _ole32.CoInitialize(None)
            hr = _shell32.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(_IID_IPropertyStore), ctypes.byref(pps))
            if hr != 0 or not pps.value:
                return None
            vtable_ptr = ctypes.cast(pps, ctypes.POINTER(ctypes.c_void_p)).contents.value
            vtable = ctypes.cast(vtable_ptr, ctypes.POINTER(ctypes.c_void_p * 8)).contents
            release = _ReleaseProto(vtable[2])
            try:
                get_value = _GetValueProto(vtable[5])
                pv = _PROPVARIANT()
                hr = get_value(pps, ctypes.byref(_PKEY_AppUserModel_ID), ctypes.byref(pv))
                result = None
                if hr == 0 and pv.vt == _VT_LPWSTR and pv.data[0]:
                    result = ctypes.wstring_at(pv.data[0])
                _ole32.PropVariantClear(ctypes.byref(pv))
                return result
            finally:
                release(pps)
        except Exception:
            return None


    # Where each browser keeps its own Local State file -- the same JSON file
    # that backs the in-browser profile switcher, keyed by literal profile
    # folder name ("Default", "Profile 2", ...). Confirmed empirically that the
    # AUMI encodes that folder name with spaces stripped (folder "Profile 4" ->
    # AUMI suffix "Profile4"), so lookups below normalize both sides the same
    # way rather than assuming an exact match.
    _PROFILE_DATA_DIRS = {
        "chrome.exe": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data"),
        "msedge.exe": os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data"),
    }


    def _normalize_profile_key(text):
        return text.replace(" ", "").lower()


    def _read_profile_display_names(process_name):
        """{normalized profile folder name -> the name Chrome/Edge itself shows
        for it} straight from Local State -- e.g. folder "Profile 4" might be
        signed into an account also used by another profile, in which case
        Chrome shows "Lucas (Person 1)" (its own disambiguated shortcut_name)
        rather than the generic "name" field alone; shortcut_name is preferred
        when both are present, since it's the more specific, recognizable one.
        Returns {} on any failure (file missing, malformed, mid-write by the
        browser itself) -- a friendlier label is a nice-to-have, never worth
        crashing the picker over."""
        data_dir = _PROFILE_DATA_DIRS.get((process_name or "").lower())
        if not data_dir:
            return {}
        local_state_path = os.path.join(data_dir, "Local State")
        try:
            with open(local_state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            info_cache = data.get("profile", {}).get("info_cache", {})
            names = {}
            for folder, info in info_cache.items():
                display = (info.get("shortcut_name") or info.get("name") or "").strip()
                if display:
                    names[_normalize_profile_key(folder)] = display
            return names
        except Exception:
            return {}


    _DEFAULT_PROFILE_AUMI = {
        "chrome.exe": "Chrome",
        "msedge.exe": "MSEdge",
    }


    def list_known_profile_aumis(process_name):
        """Every AUMI a profile of this browser could have, whether or not it
        currently has a window open -- read straight from Local State's
        info_cache (same file _read_profile_display_names uses), rather than
        needing a live window to read one off of (see get_window_aumi). Lets the
        picker offer a profile to block as a precaution before it's ever opened,
        not just react to one already running. Returns [] on any failure, for
        the same reasons as _read_profile_display_names."""
        data_dir = _PROFILE_DATA_DIRS.get((process_name or "").lower())
        default_aumi = _DEFAULT_PROFILE_AUMI.get((process_name or "").lower())
        if not data_dir or not default_aumi:
            return []
        local_state_path = os.path.join(data_dir, "Local State")
        try:
            with open(local_state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            info_cache = data.get("profile", {}).get("info_cache", {})
            return [
                default_aumi if folder == "Default" else f"{default_aumi}.UserData.{folder.replace(' ', '')}"
                for folder in info_cache
            ]
        except Exception:
            return []


    def describe_browser_profile_aumi(process_name, aumi):
        """A friendlier label for the picker UI than the raw AUMI -- Chrome/Edge
        encode the profile directory name after ".UserData." (e.g.
        "Chrome.UserData.Profile4"), which is just the folder name (also shown
        in chrome://version), not the display name the user actually sees in
        the profile switcher. Looks that real name up from the browser's own
        Local State file (_read_profile_display_names) and falls back to the
        raw folder name / "Default" / the bare AUMI, in that order, if the
        lookup can't find or read it."""
        if not aumi:
            return process_name
        marker = ".UserData."
        if marker in aumi:
            folder_suffix = aumi.split(marker, 1)[1]
        elif aumi.lower() in ("chrome", "msedge"):
            folder_suffix = "Default"
        else:
            return f"{process_name} — {aumi}"

        display = _read_profile_display_names(process_name).get(_normalize_profile_key(folder_suffix))
        return f"{process_name} — {display or folder_suffix}"


    def is_blocked_window(process_name, hwnd):
        """Whether hwnd should be treated as blocked: session_manager.is_blocked()'s
        ordinary process-name check, OR -- for a browser where every profile
        shares one process (session_manager.MULTI_PROFILE_BROWSER_PROCESSES) --
        this specific window belonging to a blocked profile. Lets a session
        block just one Chrome/Edge profile without blocking the browser (and
        every other open profile) outright, and without needing the browser
        extension installed in every profile."""
        if session_manager.is_blocked(process_name):
            return True
        if process_name and process_name.lower() in session_manager.MULTI_PROFILE_BROWSER_PROCESSES:
            aumi = get_window_aumi(hwnd)
            if aumi and session_manager.is_blocked_browser_profile(aumi):
                return True
        return False


    def soft_lock_warning(offending_process_name=None, hwnd=None):
        if session_manager.in_enforcement_grace():
            return
        status = session_manager.get_status()
        if status.get("source") == "review":
            message = f"Finish {status.get('reviewProblemName') or 'this review'} first"
        else:
            last_ok = status["lastAcceptableProcess"] or "your focus app"
            message = f"You're off track. Back to {last_ok}?"

        # Covers just the offending window's own rectangle, not the whole
        # screen -- soft lock's point is a warning the user can't just keep
        # reading THAT page underneath for the warning's duration, not a
        # full-screen takeover. No hwnd (or a window that's gone by the time
        # GetWindowRect runs) just means no cover at all, not a full-screen
        # fallback -- see hard_lock_redirect for the "no blackout at all" case
        # this deliberately isn't.
        blackout_rect = _window_rect(hwnd) if hwnd else None
        # A single GetWindowRect snapshot goes stale the moment the user
        # drags or resizes the offending window during the overlay's 5s+
        # lifetime -- the blackout then sits over wherever the window *was*,
        # not where it actually is, looking like a small, misplaced black
        # box instead of covering the app. Handing down a live re-query
        # callback (instead of just the one-time rect) lets the overlay keep
        # tracking the real window for as long as it's shown.
        blackout_rect_provider = (lambda: _window_rect(hwnd)) if hwnd else None
        _show_lock_overlay(
            message,
            duration_ms=5000,
            offending_process_name=offending_process_name,
            blackout_rect=blackout_rect,
            blackout_rect_provider=blackout_rect_provider,
        )


    # Shown once per violation, whichever path caught it -- hard_lock_redirect
    # (the window was in the foreground) or show_blocked_notice
    # (sweep_minimize_blocked_windows caught it open in the background, or a
    # second/third top-level window of the same already-notified process).
    # Keyed on process name and shared across both call sites so a single
    # switch to a blocked app never produces more than one popup: without
    # this, an app with several top-level windows (a floating call overlay,
    # a notification window, an updater dialog) triggered one overlay per
    # window -- three separate popups for what the user experienced as one
    # violation, each cascaded to a different corner and racing each other's
    # raise_()/activateWindow() ticks, which is what read as "flashing".
    _last_violation_notice = {}
    _VIOLATION_NOTICE_COOLDOWN_SECONDS = 3

    _VIOLATION_MOTIVATIONS = (
        "Stay focused. You've got this.",
        "Back on track. Keep going.",
        "One distraction closer to done.",
        "Eyes on the prize.",
        "You know what you're here to do.",
        "Small steps still count. Keep moving.",
    )

    def _show_violation_notice(process_name):
        """The single notice shown for a blocklisted app getting minimized --
        which app, which violation number this session, a quick motivational
        line, and (via _LockOverlay's own ticking time label) the session's
        remaining time. Always 3 seconds with the progress bar draining over
        that span, and deduped per process so multiple windows/call sites for
        the same violation never stack more than one popup."""
        if session_manager.in_enforcement_grace():
            return                 # being tidied away as the session began: no notice
        now = time.time()
        key = (session_manager.get_status().get("sessionId"), process_name or "__unknown__")
        if now - _last_violation_notice.get(key, 0) < _cooldown(process_name, _VIOLATION_NOTICE_COOLDOWN_SECONDS):
            return
        _last_violation_notice[key] = now

        status = session_manager.get_status()
        if status.get("source") == "review":
            message = f"Finish {status.get('reviewProblemName') or 'this review'} first"
        else:
            label = process_name or "That app"
            title = f"{label} blocked, violation #{status['violationCount']}"
            message = f"{title}\n{random.choice(_VIOLATION_MOTIVATIONS)}"
        _show_lock_overlay(
            message,
            duration_ms=3000,
            offending_process_name=process_name,
            # No blackout -- hard lock already minimizes the offending window
            # and (via _hide_taskbar_preview) hides its taskbar hover preview;
            # a screen-covering overlay on top of a plain redirect/minimize is
            # the taskbar-hover-cheese's fix, not something this needs too.
        )


    def hard_lock_redirect(offending_process_name=None):
        """Minimizes the offending foreground window (unless it's exempt/our own
        process), then brings the last acceptable (non-blocklisted) app's window
        back to the foreground without disturbing its size or snap position.

        Note: a previous version of this deliberately skipped minimizing the
        offending window at all, after it turned out to close a lightweight
        background WPM-tracker app outright instead of minimizing it (some
        fragile/minimal apps mishandle a forced SW_MINIMIZE that way). Minimizing
        is back by explicit request — actually enforcing hard lock means the
        offending window shouldn't still be sitting there — with the understanding
        that this same class of fragile app could in principle hit the same issue
        again. It's wrapped in try/except and skipped entirely for exempt/system
        processes, which is the extent of the safety net here."""
        hwnd = win32gui.GetForegroundWindow()
        hwnd_process = None
        hwnd_pid = None
        try:
            _, hwnd_pid = win32process.GetWindowThreadProcessId(hwnd)
            hwnd_process = psutil.Process(hwnd_pid).name()
        except Exception:
            pass

        # Re-check against the blocklist too, not just is_exempt() — the
        # foreground window can change between the polling tick that detected
        # this violation and this call actually running (e.g. the user already
        # switched to an allowed app in that gap). Minimizing whatever happens
        # to be foreground right now without this check could minimize a
        # window that's no longer the violation at all.
        if (
            hwnd
            and not session_manager.is_exempt(hwnd_process, hwnd_pid)
            and hwnd_process
            and is_blocked_window(hwnd_process, hwnd)
        ):
            try:
                # Order matters: DWMWA_FORCE_ICONIC_REPRESENTATION must be set
                # *before* the minimize starts, not after. Setting it while the
                # genie/minimize animation is already in flight makes DWM expect
                # a custom iconic bitmap for the frame it's mid-way through
                # compositing, get nothing (the app never supplies one), and
                # render that frame solid black instead -- sized to the window's
                # own screen bounds, which is the whole screen for a maximized
                # window. This is the "whole screen flashes black on minimize"
                # bug; setting the attribute first means DWM already knows not
                # to expect live content before the transition ever starts.
                _hide_taskbar_preview(hwnd, True)
                win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            except Exception:
                pass

        last_acceptable = session_manager.get_last_acceptable_process()
        target_hwnd = _find_window_by_process_name(last_acceptable) if last_acceptable else None
        if target_hwnd:
            try:
                # Only restore if it's actually minimized — calling SW_RESTORE on
                # a window that's already visible (e.g. snapped to half the
                # screen) can reset it back to its pre-snap size, which is the
                # "other window shrinks" bug this guards against.
                if win32gui.IsIconic(target_hwnd):
                    win32gui.ShowWindow(target_hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(target_hwnd)
            except Exception:
                pass

        _show_violation_notice(offending_process_name or hwnd_process)


    def sweep_minimize_blocked_windows():
        """Minimizes every visible, non-iconic window belonging to a blocklisted
        process -- not just whichever one happens to be in the foreground on a
        given poll tick. hard_lock_redirect() alone only ever reacts to the
        current foreground window, so a blocklisted app that's open in the
        background (already running before the session started, or reopened in
        the gap between two polls without ever becoming the foreground window,
        or simply not fully focused yet by the time this tick's foreground
        check ran) would otherwise just sit there, unminimized and usable,
        until the user happened to switch to it directly.

        Returns a list of (process_name, hwnd) actually minimized this call
        (i.e. the ones that weren't already iconic) -- window_tracker.py's
        polling loop uses this to raise the same violation/overlay treatment as
        the foreground-focused path, since a window caught here never otherwise
        passes through that code and would silently vanish with no way to
        unblock it. hwnd is included (not just the name) so the caller can key
        its own notice cooldown on the exact window, the same reasoning as
        HARD_REDIRECT_COOLDOWN_SECONDS's hwnd-keyed cooldown: a process-name-only
        cooldown can't tell "this exact window keeps coming right back" (needs
        throttling, or a stuck popup spams a notice every tick) apart from "the
        user restored/reopened a window they haven't been told about yet"
        (deserves an immediate notice)."""
        minimized = []

        def callback(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            # Not a title check -- a blocked app that clears its own window title
            # (deliberately or just transiently, e.g. mid-navigation) used to be
            # invisible to this sweep entirely, letting it sit open and usable in
            # the background for the rest of the session. GW_OWNER == 0 is the
            # standard "is this a real top-level window" test instead -- it still
            # skips the small owned/tool windows (tooltips, dropdown popups) this
            # check was originally guarding against, just not on title alone.
            if win32gui.GetWindow(hwnd, win32con.GW_OWNER) != 0:
                return
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                name = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                return
            if session_manager.is_exempt(name, pid):
                return
            if not is_blocked_window(name, hwnd):
                return

            # Not skipped just because it's already iconic -- a window that
            # arrives here already minimized (started minimized, or the user
            # minimized it manually before this sweep ever saw it visible)
            # used to never get this call at all, since the old early-return
            # above bailed on any already-iconic window before reaching it.
            # hard_lock_redirect's own independent minimize+hide call only
            # ever fires when the window is genuinely in the foreground, so a
            # window that never became the foreground window would stay
            # peek-visible on hover/Alt+Tab indefinitely -- "only blocked once
            # you've actually switched into it" was exactly this gap.
            # _hide_taskbar_preview is idempotent (safe to call again on an
            # hwnd it's already hidden), so reapplying every tick is harmless.
            was_iconic = win32gui.IsIconic(hwnd)
            try:
                # Same ordering fix as hard_lock_redirect -- set the DWM
                # attribute before minimizing, not after, so DWM never tries to
                # composite the in-flight minimize animation against a custom
                # iconic bitmap that's never supplied (see the comment there).
                _hide_taskbar_preview(hwnd, True)
                if not was_iconic:
                    win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
                    minimized.append((name, hwnd))
            except Exception:
                pass

        win32gui.EnumWindows(callback, None)
        _release_windows_no_longer_blocked()
        return minimized


    def show_blocked_notice(process_name):
        """Shows the lock overlay (with its "Unblock" button) for a window that
        sweep_minimize_blocked_windows() just minimized, without touching
        whatever's actually in the foreground right now -- unlike
        hard_lock_redirect(), which assumes the blocked app IS the foreground
        window and redirects focus away from it. A sweep-caught window usually
        isn't the foreground window (that's exactly why the foreground check
        missed it), so redirecting focus here would yank it away from whatever
        the user is legitimately doing instead. Routed through the same
        _show_violation_notice() as hard_lock_redirect -- see its dedup
        comment for why this must never build its own separate overlay."""
        _show_violation_notice(process_name)


    def restore_window_for_process(process_name):
        """Un-minimizes and foregrounds process_name's window, if it has one --
        called right after a mid-session unblock so "let this through" is
        immediately visible. Without this, a window that hard lock already
        minimized before the unblock stays minimized: the user has to go dig
        it out of the taskbar themselves, and in the meantime it looks
        identical to "the unblock didn't work" even though processBlocklist
        was updated correctly."""
        _unhide_windows_of_process(process_name)
        hwnd = _find_window_by_process_name(process_name)
        if not hwnd:
            return
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            # Undo _hide_taskbar_preview from whichever minimize caught this
            # window -- it's no longer blocked, so its taskbar preview/Peek
            # should behave normally again like any other allowed app.
            _hide_taskbar_preview(hwnd, False)
        except Exception:
            pass


    def _find_window_by_process_name(process_name):
        found = {"hwnd": None}

        def callback(hwnd, _):
            if found["hwnd"] is not None:
                return
            if not win32gui.IsWindowVisible(hwnd):
                return
            if not win32gui.GetWindowText(hwnd):
                return
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                name = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                return
            if name.lower() == process_name.lower():
                found["hwnd"] = hwnd

        win32gui.EnumWindows(callback, None)
        return found["hwnd"]


    # DWM window attribute (dwmapi.h), same undocumented-in-win32con family as
    # the taskbar-preview attributes above. GetWindowRect includes the several
    # pixels of invisible resize-border padding DWM adds around a window's
    # actual visible frame (a bigger gap than it sounds -- observed well over
    # 10px on some apps) -- exactly what made soft lock's blackout overlay
    # look "off": it covered a rect a bit larger than, and offset from, what's
    # actually drawn on screen, so an edge or corner of the real window peeked
    # out from under it. DWMWA_EXTENDED_FRAME_BOUNDS asks DWM for the bounds
    # it actually composites on screen instead -- the same rect Alt+Tab/
    # taskbar-peek thumbnails use -- so the blackout matches what the user
    # actually sees, not the padded hit-test rect.
    _DWMWA_EXTENDED_FRAME_BOUNDS = 9

    # Explicit argtypes/restype, rather than relying on ctypes' default
    # marshaling -- without this, ctypes guesses each argument's C type from
    # the Python value it's given, and on 64-bit Windows a plain Python int
    # for hwnd isn't guaranteed to marshal as the pointer-sized HWND the real
    # signature expects. Declaring the real signature up front is what every
    # other raw-ctypes DWM call in this codebase (_hide_taskbar_preview's
    # DwmSetWindowAttribute above) should arguably also do, but is especially
    # worth pinning down here since a silently wrong/truncated hwnd would
    # make this call fail (or worse, return a bogus rect) unpredictably
    # depending on the handle's actual value, not obviously broken every time.
    ctypes.windll.dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ]
    ctypes.windll.dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def _window_rect(hwnd):
        """(left, top, width, height) for hwnd, or None if it's gone/invalid by
        the time this runs -- soft_lock_warning's own hwnd->rect lookup, kept
        here (not in qt_ui/enforcer_overlay.py) since that module has no win32
        dependency of its own."""
        rect = wintypes.RECT()
        try:
            hresult = ctypes.windll.dwmapi.DwmGetWindowAttribute(
                hwnd,
                _DWMWA_EXTENDED_FRAME_BOUNDS,
                ctypes.byref(rect),
                ctypes.sizeof(rect),
            )
            if hresult != 0:
                raise OSError(f"DwmGetWindowAttribute failed: {hresult:#x}")
            left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
        except Exception:
            try:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            except Exception:
                return None
        if right <= left or bottom <= top:
            return None
        return (left, top, right - left, bottom - top)


    def _show_lock_overlay(
        message, duration_ms, offending_process_name=None, blackout_rect=None, blackout_rect_provider=None
    ):
        """Shows a small always-on-top, borderless popup for duration_ms while a
        progress bar fills, then closes automatically. It repeatedly raises and
        refocuses itself so it's hard to ignore, but deliberately does not take
        a system-wide input grab -- that would freeze every other running app
        (any background exe's window, tray flyouts, etc.), not just the
        offending one.

        Built on the Qt main thread via qt_gui_thread.run_on_gui_thread() rather
        than constructed here directly -- Qt widgets, like the Tk widgets this
        replaced, may only be touched from the thread that owns the
        QApplication (this app's main thread; see main.py), and this function
        runs on window_tracker's polling thread instead.

        Guarded two ways against ever getting stuck open: the overlay's own
        tick-driven close, and a backup timer -- see qt_ui/enforcer_overlay.py.

        offending_process_name, when known, adds an "Unblock" button -- lets
        the user let that exe through for the rest of the session without
        ending hard/soft lock enforcement entirely, same as the "Pick Apps to
        Blocklist" picker's own removal flow, just reachable from the moment of
        redirect itself.

        blackout_rect, when given, covers exactly that (left, top, width,
        height) in solid black (qt_ui/enforcer_overlay.py's _BlackoutOverlay)
        alongside the small notification popup, for the same duration -- only
        soft_lock_warning passes one, sized to the offending window itself (not
        the whole screen), so its warning can't just be read straight through
        for the duration it's up. hard_lock_redirect and show_blocked_notice
        never pass one: hard lock already minimizes the window and hides its
        taskbar preview, and show_blocked_notice's window is usually in the
        background, where covering anything would hide unrelated, allowed work.
        """
        qt_gui_thread.run_on_gui_thread(
            lambda: enforcer_overlay.build_overlay(
                message,
                duration_ms,
                offending_process_name,
                blackout_rect=blackout_rect,
                blackout_rect_provider=blackout_rect_provider,
            )
        )


    # --- Instant re-minimize on click (hard lock only) ---
    #
    # window_tracker's poll loop already catches a blocked app the moment it
    # becomes the foreground window and re-minimizes it -- but only on its next
    # ~1.5s tick, long enough for the user to see the window pop open before it
    # gets yanked away. There's no way to actually veto another process's own
    # window from ever showing at all (that would need a hook running inside
    # that process), but a WinEvent hook on EVENT_SYSTEM_FOREGROUND fires the
    # instant Windows itself reports the foreground change, which is fast enough
    # that clicking the taskbar icon reads as "does nothing" -- the window is
    # still there, still listed, but immediately snaps back down.
    _EVENT_SYSTEM_FOREGROUND = 0x0003
    _WINEVENT_OUTOFCONTEXT = 0x0000
    _WINEVENT_SKIPOWNPROCESS = 0x0002
    _OBJID_WINDOW = 0
    _PM_REMOVE = 0x0001

    _user32 = ctypes.windll.user32

    _WinEventProcType = ctypes.WINFUNCTYPE(
        None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
        ctypes.c_long, ctypes.c_long, wintypes.DWORD, wintypes.DWORD,
    )
    _user32.SetWinEventHook.restype = wintypes.HANDLE
    _user32.SetWinEventHook.argtypes = [
        wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, _WinEventProcType,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    ]
    _user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]

    # This callback used to keep its own separate hwnd -> time.time() cooldown
    # here before logging a violation, entirely unshared with
    # window_tracker.py's poll loop's own process-name-keyed one -- see
    # record_violation_deduped() below (defined after this if/else block,
    # so it's available on both platforms) for why that was a real
    # double-counting risk and how it's fixed now.


    def _on_foreground_changed(hwineventhook, event, hwnd, id_object, id_child, id_event_thread, dwms_event_time):
        try:
            if id_object != _OBJID_WINDOW or not hwnd:
                return
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            process_name = psutil.Process(pid).name()
            note_foreground(process_name)        # every change, so it is known what each window came up over
            if session_manager.get_lock_mode() != "hard":
                return
            status = session_manager.get_status()
            if not status["isActive"] or status["isPaused"] or status["isBreak"]:
                return

            if session_manager.is_exempt(process_name, pid):
                return
            if not is_blocked_window(process_name, hwnd):
                return

            _hide_taskbar_preview(hwnd, True)
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)

            record_violation_deduped(process_name)
            show_blocked_notice(process_name)
        except Exception:
            pass


    _win_event_callback = _WinEventProcType(_on_foreground_changed)


    def run_instant_reminimize_watcher(stop_event):
        """Runs a Windows message loop on the calling thread until stop_event is
        set -- intended to be launched on its own dedicated daemon thread (see
        main.py), never window_tracker's polling thread (a plain sleep loop, no
        message pump) or Qt's main thread (must stay free for Qt's own event
        loop). WINEVENT_OUTOFCONTEXT callbacks are only ever delivered through
        the hooking thread's own message queue, so without a real message loop
        here the hook would silently never fire."""
        hook = _user32.SetWinEventHook(
            _EVENT_SYSTEM_FOREGROUND, _EVENT_SYSTEM_FOREGROUND, None,
            _win_event_callback, 0, 0, _WINEVENT_OUTOFCONTEXT | _WINEVENT_SKIPOWNPROCESS,
        )
        if not hook:
            return
        try:
            msg = wintypes.MSG()
            while not stop_event.is_set():
                if _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, _PM_REMOVE):
                    _user32.TranslateMessage(ctypes.byref(msg))
                    _user32.DispatchMessageW(ctypes.byref(msg))
                else:
                    stop_event.wait(0.05)
        finally:
            _user32.UnhookWinEvent(hook)


# Shared, cross-platform choke point for logging a process-blocklist
# violation, used by BOTH window_tracker.py's ~1.5s poll loop (the
# foreground check and sweep_minimize_blocked_windows()) and, on Windows,
# _on_foreground_changed()'s instant WinEvent hook above. Those two used to
# keep entirely separate, unshared cooldown trackers -- window_tracker.py's
# own process-name-keyed dict, this module's own hwnd-keyed
# _last_instant_violation dict -- with no way for either to know the other
# had already logged the exact same real-world event. Under timing skew
# (the instant hook reacts the moment Windows reports a foreground change,
# well under one poll tick; the poll loop's own tick can have already
# sampled that same foreground window a moment earlier), the same physical
# "switched to a blocked app" event could get counted by both, inflating
# violationCount.
#
# Deliberately NOT folded into session_manager.record_violation() itself --
# that function stays a plain "log one violation, unconditionally" primitive
# (existing tests, and any future caller, may legitimately want to record
# two genuinely separate violations back-to-back with no gap). This dedup
# is purely about recognizing "these two calls are almost certainly reports
# of the one same event", which is a property of *how* the two callers
# observe the world, not of what record_violation() itself should do. See
# DESIGN_DECISIONS.txt for the full writeup of this choice.
#
# Keyed on process name (lowercased), not hwnd -- window_tracker.py's poll
# loop only ever knows a process name at the point it would call this
# (get_active_window() gives it one, but a sweep-caught window is reported
# as (process_name, hwnd) pairs where the hwnd is incidental), so hwnd
# can't be the shared key both paths agree on. Its own lock (not
# session_manager's or review_store's) since it's touched from
# window_tracker's polling thread and this module's own dedicated WinEvent
# watcher thread, two threads with no other shared lock between them.
_violation_dedup_lock = threading.Lock()
_last_recorded_violation = {}  # process_name.lower() -> time.time()
VIOLATION_RECORD_COOLDOWN_SECONDS = 5

# An app he opens comes up from the taskbar, Alt+Tab, Start or a notification. One that jumps straight over his work
# raised itself (Discord does): that is minimized every time, but said and counted once in a while.
OWN_POPUP_COOLDOWN_SECONDS = 120
_PICKED_FROM = {"explorer.exe", "shellexperiencehost.exe", "searchhost.exe", "searchapp.exe",
                "startmenuexperiencehost.exe"}
_foreground = [""]
_raised_itself = {}  # process_name.lower() -> whether its latest appearance was its own doing


def note_foreground(process_name):
    name, before = (process_name or "").lower(), _foreground[0]
    _foreground[0] = name
    if before and name != before:
        _raised_itself[name] = before not in _PICKED_FROM


def _cooldown(process_name, usual):
    return OWN_POPUP_COOLDOWN_SECONDS if _raised_itself.get((process_name or "").lower()) else usual


def record_violation_deduped(process_name):
    """Calls session_manager.record_violation(process_name) unless another
    call for the same process name landed within the last
    VIOLATION_RECORD_COOLDOWN_SECONDS -- see the module-level comment above
    for why this exists and why the dedup lives here rather than in
    session_manager.record_violation() itself. Every real call site that
    used to call session_manager.record_violation() directly for a
    poll-loop- or WinEvent-observed violation now routes through this
    instead; nothing about the enforcement actions themselves (minimize,
    redirect, overlay) is gated by this -- only whether the violation gets
    logged/counted."""
    if session_manager.in_enforcement_grace():
        return                     # apps that were already open as the session began are minimized, not counted
    key = (session_manager.get_status().get("sessionId"), (process_name or "").lower())
    now = time.time()
    with _violation_dedup_lock:
        last = _last_recorded_violation.get(key, 0.0)
        if now - last < _cooldown(process_name, VIOLATION_RECORD_COOLDOWN_SECONDS):
            return
        _last_recorded_violation[key] = now
    session_manager.record_violation(process_name)