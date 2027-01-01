"""Active window detection and the polling loop that drives enforcement."""
import sys
import time

# Both platform-agnostic -- enforcer.py dispatches internally, and
# session_manager.py has no Windows-only imports of its own -- and both are
# needed by run_polling_loop() below, which is defined once, unconditionally,
# after the platform-specific if/else. They must be imported here, above that
# if/else, not inside the Windows-only branch: run_polling_loop is still
# reached on macOS, and a name only bound inside the (never-taken) Windows
# branch would raise NameError on its first tick -- silently, since the loop's
# own try/except swallows it, spinning forever while doing nothing.
import enforcer
import activity
import screentime_store
import session_manager
import taskbar_quiet
from calendar_log import logger

# Windows covers a blocked window when he goes to it; only a Mac still hides what is open behind.
SWEEP_HIDES = sys.platform == "darwin"

if sys.platform == "darwin":
    import os as _os
    _mac_os_dir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "mac-os")
    if _mac_os_dir not in sys.path:
        sys.path.insert(0, _mac_os_dir)
    from mac_os import window_tracker_mac as _mac

    get_active_window = _mac.get_active_window
    list_running_apps = _mac.list_running_apps
    list_browser_profile_windows = _mac.list_browser_profile_windows
    list_known_browser_profiles = _mac.list_known_browser_profiles
    POLL_INTERVAL_SECONDS = _mac.POLL_INTERVAL_SECONDS
    HARD_REDIRECT_COOLDOWN_SECONDS = _mac.HARD_REDIRECT_COOLDOWN_SECONDS
    FAST_POLL_SECONDS = _mac.FAST_POLL_SECONDS
else:
    import psutil
    import win32gui
    import win32process

    POLL_INTERVAL_SECONDS = 1.5
    FAST_POLL_SECONDS = None          # Windows keeps the one interval

    # Some apps (observed with Discord) don't actually leave the foreground when
    # hard_lock_redirect() minimizes them -- a stray popup/overlay window belonging
    # to the same process regrabs focus almost immediately, or the redirect's
    # SetForegroundWindow race loses to the app re-asserting itself. Since the
    # hard-lock branch below resets last_flagged_process to None right after
    # redirecting (so a genuine re-open by the user still counts as a fresh
    # violation), a process that never actually leaves foreground was retriggering
    # hard_lock_redirect() on *every* poll tick -- each call re-issuing
    # SW_MINIMIZE/SetForegroundWindow (visible as the app's window flashing) and
    # spawning another lock overlay (visible as several piling up on screen) every
    # 1.5s for as long as it stayed stuck. This cooldown limits how often the same
    # offending process can be redirected, without touching how often violations
    # are recorded.
    HARD_REDIRECT_COOLDOWN_SECONDS = POLL_INTERVAL_SECONDS * 3
    # Minimum gap between logging two violations for the same process now
    # lives in enforcer.VIOLATION_RECORD_COOLDOWN_SECONDS instead of a
    # constant here -- see enforcer.record_violation_deduped()'s module-level
    # comment for why that dedup had to move to a place both this poll loop
    # and enforcer.py's own instant WinEvent hook could share.


    def get_active_window():
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        process_name = None
        pid = None
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            process_name = psutil.Process(pid).name()
        except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
            process_name = None
        return {"title": title, "process_name": process_name, "pid": pid, "hwnd": hwnd}


    def list_running_apps():
        """Enumerates visible top-level windows and returns one entry per unique
        process name (first window title found for it), for the app picker."""
        apps = {}

        def callback(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                process_name = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                return
            key = process_name.lower()
            if key not in apps:
                apps[key] = {"process_name": process_name, "window_title": title}

        win32gui.EnumWindows(callback, None)
        return list(apps.values())


    def list_browser_profile_windows():
        """Enumerates visible top-level windows belonging to a multi-profile
        browser (session_manager.MULTI_PROFILE_BROWSER_PROCESSES) and returns
        one entry per unique AUMI -- one per currently-open profile window --
        for the app picker's "block just one browser profile" section. Only
        profiles with a window open *right now* can be offered, since a
        profile's AUMI isn't known until Windows actually reads it off a real
        window (see enforcer.get_window_aumi)."""
        seen = {}

        def callback(hwnd, _):
            if not win32gui.IsWindowVisible(hwnd):
                return
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                process_name = psutil.Process(pid).name()
            except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
                return
            if process_name.lower() not in session_manager.MULTI_PROFILE_BROWSER_PROCESSES:
                return
            aumi = enforcer.get_window_aumi(hwnd)
            if not aumi or aumi in seen:
                return
            seen[aumi] = {
                "process_name": process_name,
                "aumi": aumi,
                "label": enforcer.describe_browser_profile_aumi(process_name, aumi),
                "window_title": title,
            }

        win32gui.EnumWindows(callback, None)
        return list(seen.values())


    def list_known_browser_profiles():
        """The full "block just one browser profile" candidate list for the app
        picker: every profile Chrome/Edge know about (enforcer.list_known_profile_aumis,
        read from each browser's Local State), merged with which of those
        currently have a window open (list_browser_profile_windows()) -- listed
        as a precaution even when not running right now, since the point of
        picking a profile to block is usually to stop it being opened in the
        first place, not just to react to it already being open."""
        running_by_aumi = {p["aumi"]: p for p in list_browser_profile_windows()}

        merged = {}
        for process_name in session_manager.MULTI_PROFILE_BROWSER_PROCESSES:
            for aumi in enforcer.list_known_profile_aumis(process_name):
                merged[aumi] = {
                    "process_name": process_name,
                    "aumi": aumi,
                    "label": enforcer.describe_browser_profile_aumi(process_name, aumi),
                    "is_running": False,
                }

        for aumi, running_profile in running_by_aumi.items():
            # A window is ground truth for process_name/aumi/window_title -- the
            # disk-derived entry only ever fills in when there's no live window.
            merged[aumi] = {**merged.get(aumi, {}), **running_profile, "is_running": True}

        return sorted(merged.values(), key=lambda p: (not p["is_running"], p["label"]))


# Soft lock's overlay used to only ever fire once per continuous stretch of
# focus on a blocked app (gated by the same process_name != last_flagged_process
# check that also dedupes violation logging) -- staying on the same blocked
# app for the rest of the session after that one warning never nagged again.
# This is a separate cooldown so the overlay periodically re-appears while
# the user stays off-task, independent of how
# enforcer.record_violation_deduped()'s own dedupe behaves.
SOFT_LOCK_REWARN_SECONDS = 20


def release_hidden_windows_unless_hard_locked(status):
    """Hard lock hides a blocked window's taskbar preview (DWM "iconic" mode),
    which leaves the window black and unmovable if it is ever opened while
    still hidden. Only a running, unpaused, non-break hard-lock session may keep
    that; for anything else (paused, a break, a swapped-in soft session) give
    every hidden window back right away instead of waiting for a session end."""
    enforcing_hard = (
        status["isActive"] and not status["isPaused"] and not status["isBreak"]
        and status["lockMode"] == "hard"
    )
    if not enforcing_hard:
        enforcer.restore_all_taskbar_previews()


def run_polling_loop(stop_event, on_session_end=None, tray_icon=None, on_phase_change=None, on_pause_label=None):
    """Runs until stop_event is set. Intended to be launched in its own thread.

    on_session_end(summary), if given, is called once whenever a session's
    timer runs out naturally (as opposed to being ended manually via the tray
    menu or POST /session/end, which notify their own caller directly). This
    loop calls get_status() every tick specifically so that self-finalization
    happens here even if nothing else (browser extension, lock overlay) is
    polling /status — otherwise a session could expire with no notification
    ever firing.

    on_phase_change(info), if given, is called once whenever a pomodoro
    session flips focus<->break without ending outright (see
    session_manager._advance_pomodoro_locked) -- info is
    {"phase", "cycle", "totalCycles"}. The pomodoro's final transition (its
    last break finishing) goes through on_session_end instead, same as any
    other session ending.

    tray_icon, if given, gets update_menu() called whenever isActive/isPaused
    changes — pystray's win32 backend only rebuilds its popup menu (and so
    only re-evaluates each MenuItem's `visible` callable) when told to, not
    automatically on every right-click. Without this, the tray's Pause/Resume
    and End Session (Nuclear) items — which are only meant to show up while a
    session is running — would keep showing whatever visibility they had the
    last time update_menu() happened to run, regardless of session state
    changes made elsewhere (the API, a session ending naturally, etc).
    """
    last_flagged_process = None
    last_goal_check = 0.0
    last_menu_state = None
    last_hard_redirect = {"process": None, "hwnd": None, "time": 0.0}
    last_soft_warning = {}  # process_name -> {"hwnd": hwnd, "time": time.time()} of last soft-lock overlay shown
    last_error = None       # (repr, time) of the last tick failure that was logged -- see the bottom of the loop
    fast = False            # polling faster because a hard lock is running (Mac only)
    last_slow = 0.0         # when the once-per-POLL_INTERVAL work last ran
    # No process_name -> time cooldown tracker of this loop's own here
    # anymore -- both violation-logging call sites below go through
    # enforcer.record_violation_deduped() instead of calling
    # session_manager.record_violation() directly, which dedupes against a
    # single shared registry also used by enforcer.py's instant WinEvent
    # hook, so the same physical violation can't be counted by both paths.
    # is_new_flag below (and sweep's own was_iconic check) still avoid even
    # attempting a call for an app that's continuously been the known
    # offender since the last tick; record_violation_deduped()'s cooldown is
    # what stops that attempt and a different path's attempt for the *same*
    # underlying event from both actually landing.

    while not stop_event.is_set():
        try:
            status = session_manager.get_status()
            taskbar_quiet.reconcile(status)
            release_hidden_windows_unless_hard_locked(status)

            if tray_icon is not None:
                menu_state = (status["isActive"], status["isPaused"])
                if menu_state != last_menu_state:
                    last_menu_state = menu_state
                    try:
                        tray_icon.update_menu()
                    except Exception:
                        pass

            pending = session_manager.pop_pending_natural_end()
            if pending is not None and on_session_end is not None:
                try:
                    on_session_end(pending)
                except Exception:
                    pass

            now_tick = time.time()
            if status["isActive"] and now_tick - last_goal_check >= 5:
                last_goal_check = now_tick
                try:
                    import goal_notify
                    reached = goal_notify.check(status)
                    if reached:
                        import calendar_toast
                        minutes = int(round(reached["required"]))
                        calendar_toast.show_toast(
                            "Daily target reached",
                            f"{reached['name']}: {minutes} minute{'s' if minutes != 1 else ''} done for today.")
                except Exception:
                    pass

            to_label = session_manager.pop_pending_label()
            if to_label is not None and on_pause_label is not None:
                try:
                    on_pause_label(to_label)
                except Exception:
                    pass

            break_over = session_manager.pop_break_over()
            if break_over is not None:
                try:
                    import calendar_toast
                    calendar_toast.show_toast(
                        "Your break is up",
                        f"The {break_over} minutes you set are over. Still on break? Time past now uses your pause budget.")
                except Exception:
                    pass

            pending_phase = session_manager.pop_pending_phase_change()
            if pending_phase is not None:
                if pending_phase["phase"] == "break":
                    # A break must actually mean "the task is off" --
                    # without this, a window hard-lock hid from Alt+Tab/
                    # taskbar preview (enforcer._hide_taskbar_preview) stays
                    # hidden for the whole break, same reason end_session()
                    # calls this on every real session end.
                    try:
                        enforcer.restore_all_taskbar_previews()
                    except Exception:
                        pass
                if on_phase_change is not None:
                    try:
                        on_phase_change(pending_phase)
                    except Exception:
                        pass

            # Screen time is tracked unconditionally -- unlike everything
            # below this, it has nothing to do with whether a focus session
            # is running. Core shell/system processes and our own process
            # (session_manager.is_exempt) are skipped so the tally isn't
            # dominated by explorer.exe/Carmen Focus itself.
            window = get_active_window()
            process_name = window["process_name"]
            pid = window["pid"]
            hwnd = window["hwnd"]
            # With the faster hard-lock polling, screen time and the sweep of every app keep their old pace.
            slow_due = not fast or time.time() - last_slow >= POLL_INTERVAL_SECONDS
            if slow_due:
                last_slow = time.time()
            if slow_due and process_name and not session_manager.is_exempt(process_name, pid) and activity.is_active(process_name):
                screentime_store.add_app_seconds(process_name, POLL_INTERVAL_SECONDS)

            if status["isActive"] and not status["isPaused"] and not status["isBreak"]:
                if session_manager.is_exempt(process_name, pid):
                    # Core shell/system processes (taskbar, alt-tab, wifi/time
                    # flyouts) and our own tray/popup windows are never
                    # violations — don't touch dedupe state either way.
                    pass
                elif (process_name and session_manager.in_enforcement_grace()
                      and enforcer.is_blocked_window(process_name, hwnd)):
                    # The first moments after a start or resume: whatever was already open is tidied away
                    # quietly. Nothing is counted or announced, and once the moments pass an app that is
                    # still there is judged fresh.
                    if SWEEP_HIDES and session_manager.get_lock_mode() == "hard":
                        enforcer.sweep_minimize_blocked_windows()
                    last_flagged_process = None
                    last_soft_warning.pop(process_name, None)
                elif process_name and enforcer.is_blocked_window(process_name, hwnd):
                    is_new_flag = process_name != last_flagged_process
                    if is_new_flag:
                        last_flagged_process = process_name
                        enforcer.record_violation_deduped(process_name)

                    # lock_mode is re-read fresh on every tick, unconditionally
                    # -- not just when is_new_flag is True -- so a mid-session
                    # mode change (qt_ui/picker_dialogs.py's Edit Session
                    # Rules) takes effect on the very next tick even while
                    # continuously sitting on the same already-flagged window.
                    # An earlier version only ever dispatched to
                    # hard_lock_redirect/soft_lock_warning inside the
                    # is_new_flag branch -- switching soft -> hard mid-
                    # violation without ever leaving the blocked window meant
                    # is_new_flag stayed False forever (nothing else was ever
                    # seen as foreground to reset it), so hard lock's redirect
                    # was simply never reached at all: the session's saved
                    # lockMode said "hard" but enforcement kept behaving like
                    # soft indefinitely.
                    lock_mode = session_manager.get_lock_mode()
                    now = time.time()
                    if lock_mode == "hard":
                        # Keyed on hwnd, not just process name -- a process
                        # name match alone can't tell "this exact window never
                        # actually left the foreground" (the Discord-popup
                        # case this cooldown exists for) apart from "the user
                        # closed it and reopened a brand new window of the
                        # same app" (a fresh violation that deserves an
                        # immediate redirect, not a wait for the old window's
                        # cooldown to expire).
                        recently_redirected = (
                            last_hard_redirect["process"] == process_name
                            and last_hard_redirect["hwnd"] == hwnd
                            and (now - last_hard_redirect["time"]) < HARD_REDIRECT_COOLDOWN_SECONDS
                        )
                        if not recently_redirected:
                            enforcer.hard_lock_redirect(process_name)
                            last_hard_redirect["process"] = process_name
                            last_hard_redirect["hwnd"] = hwnd
                            last_hard_redirect["time"] = now
                        elif getattr(enforcer, "rehide_blocked", None) is not None:
                            enforcer.rehide_blocked(process_name, hwnd)
                        # hard_lock_redirect() forces focus back to the last
                        # acceptable (non-blocklisted) app right here, so the
                        # dedupe check above must not keep treating this
                        # process as "already handled" — if the user alt-tabs
                        # straight back to it before the next tick observes an
                        # acceptable app (which is what normally resets this
                        # via record_acceptable), the reopened app would
                        # otherwise compare equal and get skipped, silently
                        # defeating hard lock. The cooldown above (not this
                        # reset) is what stops a stuck-in-foreground app from
                        # spamming redirects/overlays.
                        last_flagged_process = None
                    else:
                        prev = last_soft_warning.get(process_name)
                        # A different hwnd for the same process name means the
                        # window was closed and reopened (or a second window
                        # of the same app appeared) since the last warning --
                        # that's a fresh violation and deserves an immediate
                        # warning, not a wait out SOFT_LOCK_REWARN_SECONDS as
                        # if it were the same window the user never left.
                        # Comparing process name alone (the old behavior)
                        # couldn't tell those two cases apart.
                        is_new_window = prev is None or prev["hwnd"] != hwnd
                        if is_new_window or (now - prev["time"]) >= SOFT_LOCK_REWARN_SECONDS:
                            last_soft_warning[process_name] = {"hwnd": hwnd, "time": now}
                            enforcer.soft_lock_warning(process_name, hwnd)
                elif process_name:
                    session_manager.record_acceptable(process_name)
                    last_flagged_process = None

                # Everything above only ever looks at whichever window is
                # currently in the foreground on this tick. That misses two
                # cases entirely: a blocklisted app already open (but not
                # focused) when the session started, and the same app
                # reopened right after being minimized -- if it doesn't
                # happen to be the foreground window at the exact moment of
                # a poll tick, it just sits there open and usable. Sweeping
                # every visible window each tick in hard-lock mode closes
                # that gap independently of focus.
                if SWEEP_HIDES and slow_due and session_manager.get_lock_mode() == "hard":
                    swept = enforcer.sweep_minimize_blocked_windows()
                    for swept_process, _swept_hwnd in swept:
                        if session_manager.in_enforcement_grace():
                            continue           # already open as the session began: minimized, not a violation
                        enforcer.record_violation_deduped(swept_process)
                        # No cooldown needed here anymore -- enforcer.py's
                        # show_blocked_notice routes through the same
                        # process-keyed dedup as hard_lock_redirect's own
                        # notice, so calling it for every swept window (even
                        # several of the same process, or one already
                        # notified via the foreground path this same tick)
                        # never produces more than one popup per violation.
                        enforcer.show_blocked_notice(swept_process)
            else:
                # Reset dedupe state when paused or idle so the first process
                # seen after resuming is always evaluated fresh.
                last_flagged_process = None
        except Exception as exc:
            # A tick that raises used to vanish without a trace, and the loop just
            # retried it forever -- one bad status field silently switched off all
            # enforcement and screen time. Logged now, but only when the error is a
            # new one or a minute has passed, so a persistent failure can't flood
            # the log at one line per tick.
            now_t = time.time()
            if last_error is None or last_error[0] != repr(exc) or now_t - last_error[1] > 60:
                logger.exception("window_tracker: polling tick failed (will keep trying)")
                last_error = (repr(exc), now_t)

        try:
            current = session_manager.get_status()
            fast = bool(FAST_POLL_SECONDS and current["isActive"] and not current["isPaused"]
                        and not current["isBreak"] and current.get("lockMode") == "hard"
                        and enforcer.needs_fast_poll(get_active_window()["process_name"]))
        except Exception:
            fast = False
        stop_event.wait(FAST_POLL_SECONDS if fast else POLL_INTERVAL_SECONDS)
