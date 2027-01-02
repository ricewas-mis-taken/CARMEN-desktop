"""Session state machine — mirrors the browser extension's session model.

State is kept in memory and persisted to session_state.json after every
mutation so an in-progress session survives a crash/restart.
"""
import copy
import re
import json
import math
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta

import server_clock
import session_history
import state_events
import paths
import process_aliases

STATE_PATH = paths.private_path("session_state.json")

_lock = threading.Lock()

_state = {
    "isActive": False,
    "startTime": None,
    "endTime": None,
    "lockMode": "soft",
    # Apps are a block list (checked = blocked, everything else allowed);
    # domains stay an allow list (checked = allowed, everything else
    # blocked) -- a deliberate mixed model, not an oversight. See is_blocked()
    # for the process side; the browser extension applies domainWhitelist
    # itself for the domain side (this module doesn't interpret domains).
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
    # Where this session's block/allow lists and lock_mode came from:
    # "manual" (popup or picker_gui, using config.json's saved lists) or
    # "calendar-event" (a per-session override tagged with the event it came
    # from). Purely descriptive — enforcement itself doesn't branch on this,
    # it just reads domainWhitelist/lockMode as usual. Exists so the
    # extension popup can show *why* the active lists don't match what's
    # saved locally, instead of leaving the user thinking their manual
    # picks broke.
    "source": "manual",
    "eventId": None,
    "eventTitle": None,
    # Only populated for source="review" (a review timer started against a
    # task-linked topic, see qt_ui/review_tab.py's _begin_review) -- lets the
    # Tasks/Focus tabs show which problem/subject is actually being
    # reviewed right now instead of just the generic eventTitle string.
    "reviewProblemName": None,
    "reviewSubjectName": None,
    # review_store's problem id (an int, unlike the above two display
    # strings) -- the ONLY way a review session recovered after an app
    # restart (see _TopicView._resume_if_active in qt_ui/review_tab.py) can
    # still log a real review_sessions row on Finish. review_store's own
    # start_review()/finish_review() token lives in an in-memory dict that
    # deliberately does NOT survive a restart, but this whole _state dict
    # does (persisted to session_state.json) -- so this is what lets a
    # paused-then-PC-shutdown-then-resumed review still get recorded instead
    # of silently vanishing on Finish.
    "reviewProblemId": None,
    # True when the review wheel picked this review (qt_ui/review_wheel.py): the history entry keeps
    # the flag so it can say "Fated" next to the review.
    "fated": False,
    # True for a "Until I burnout" task session (tasks_store.BURNOUT_MINUTES
    # duration, see qt_ui/tasks_tab.py's _start_burnout) -- a first-class,
    # persisted flag rather than something each UI surface has to guess at
    # from duration_minutes or track in its own ephemeral widget state. The
    # latter used to be exactly how the Tasks tab did it (a local
    # self._active_is_burnout, set only by the widget instance that actually
    # clicked Start), which meant any OTHER surface observing the same
    # already-running burnout session -- the Focus tab, the tray tooltip, or
    # even a freshly-rebuilt Tasks tab card after switching tabs away and
    # back -- had no way to know it was a burnout session at all, and showed
    # a countdown from the full 8-hour ceiling instead of "Until burnout"
    # with elapsed time underneath.
    "isBurnout": False,
    # Identity of this one session, minted when it starts and carried into its
    # history entry. Two synced devices that both see it end file ONE entry.
    "sessionId": None,
    # The session that ended most recently here. A shared "nothing is running"
    # only ends the session on another computer if it says which one it ended.
    "endedSessionId": None,
    # When this state last changed, in the cloud's time (see server_clock):
    # whichever computer changed the running session last wins when two
    # computers sync it (see sync_live). Stamped by _save(), not set by hand.
    "syncUpdatedAt": None,
    # AppUserModelIDs (see enforcer.get_window_aumi) of Chrome/Edge profile
    # windows to block for just that one profile -- unlike processBlocklist,
    # which blocks chrome.exe/msedge.exe outright (every profile equally).
    # Needed because every profile of the same browser runs as ONE OS
    # process (a second `chrome.exe --profile-directory=X` launch hands off
    # to the existing process over IPC and exits), so plain process-name
    # blocking can't tell one profile's windows apart from another's -- see
    # is_blocked_browser_profile() and enforcer.is_blocked_window().
    "blockedBrowserProfiles": [],
    # Per-session "quiet taskbar" choices (see taskbar_quiet.py): hide the
    # unread-count badges on taskbar icons / stop taskbar icons flashing for
    # as long as this session is running and not paused.
    "hideTaskbarBadges": False,
    "stopTaskbarFlashing": False,
    # Non-None while a Pomodoro-style session (see start_pomodoro_session) is
    # running: {"focusMinutes", "breakMinutes", "totalCycles", "currentCycle"
    # (1-based, which focus block we're on), "phase" ("focus"/"break")}. None
    # for a plain start_session() session -- enforcement/UI code branches on
    # this being present, not on some separate "is this a pomodoro" flag.
    "pomodoro": None,
    # True only while a pomodoro session is in its "break" phase -- checked
    # everywhere enforcement decides whether to act (window_tracker's poll
    # loop, the browser extension's handleTabUrl) the same way isPaused
    # already is, so a break is enforced exactly like "the task is off"
    # without touching processBlocklist/domainWhitelist at all. Unlike
    # isPaused, the countdown keeps running during a break (it's ticking down
    # its own breakMinutes, not frozen), so this can't just reuse isPaused.
    "isBreak": False,
    # Paused sessions set aside while a different one runs (see
    # start_session()), oldest first: each is a full copy of every field above
    # as it was at that moment, plus a "parkId". Any number can wait. They
    # never enforce anything and their clocks stay frozen; when the running
    # session ends, the most recently set-aside one comes back as the current
    # (still paused) session.
    "parkedSessions": [],
    # Who set this session, when a linked guide (parent or instructor) did -- see family_sync.py.
    # None for every session the student started themselves, which is every session unless the
    # family features are switched on: {"kind": "command"|"block", "id", "name", "commandId",
    # "classSessionId", "className", "plannedMin", "blockIds", "own", "baseAllow"}. Shown as
    # "Set by <name>" on the lock popups and in the session lists, and sent along with the
    # finished session so it is filed under who set it.
    "guide": None,
    # Seconds already spent on this review in a waiting session that was folded into this one.
    "carriedSeconds": 0,
}

_DEFAULT_STATE = copy.deepcopy(_state)

# Facts about THIS computer's windows, never taken from another computer.
_LOCAL_ONLY_KEYS = ("blockedBrowserProfiles", "lastAcceptableProcess")

# Called (cheaply, from any thread) after every local change -- sync_live uses it
# to push the new state within moments instead of at its next poll.
_change_listeners = []


def add_change_listener(listener):
    _change_listeners.append(listener)

# Chromium-based browsers where every open profile shares one OS process --
# is_blocked_browser_profile() applies to windows from these, keyed by the
# window's own AppUserModelID rather than its process name/pid.
MULTI_PROFILE_BROWSER_PROCESSES = {"chrome.exe", "msedge.exe"}


def is_multi_profile_browser(process_name):
    """True for either OS's spelling (chrome.exe / Google Chrome)."""
    return process_aliases.is_multi_profile_browser(process_name)

# Index into violationLog of the most recent still-unresolved violation of
# each kind ("process" / "domain"), so record_acceptable()/
# resolve_domain_violation() can compute how long that violation lasted.
# Not persisted — deliberately transient, same trade-off as the rest of this
# app's crash-recovery story: losing an open violation's resolution on a
# restart mid-session is an acceptable simplification.
_open_violation_index = {"process": None, "domain": None}

# Set by get_status() when it notices a session's timer ran out and
# self-finalizes it — the window-polling loop (which calls get_status() every
# tick regardless of whether anything else is polling /status) drains this to
# fire a "session complete" tray notification exactly once. Manual ends (tray
# "End Session", POST /session/end) notify their own caller directly and never
# touch this.
_pending_natural_end = {"value": None}

# Set by _advance_pomodoro_locked() whenever a pomodoro session flips
# focus<->break (but doesn't end outright) -- drained by the same
# window-polling loop that drains _pending_natural_end, to fire a "break
# time"/"back to focus" toast exactly once per transition. A pomodoro's
# final transition (last break finishing) goes through _pending_natural_end
# instead, same as any other session ending.
_pending_phase_change = {"value": None}

# Core Windows shell / system processes that are never treated as violations,
# regardless of the session blocklist. Without this, enforcement fights the
# taskbar, alt-tab, wifi/time flyouts, and the shell itself — and minimizing
# explorer.exe specifically has been observed to crash it and disturb the
# size of unrelated snapped windows.
ALWAYS_ALLOWED_PROCESSES = {
    "explorer.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "searchapp.exe",
    "startmenuexperiencehost.exe",
    "applicationframehost.exe",
    "textinputhost.exe",
    "lockapp.exe",
    "dwm.exe",
    "sihost.exe",
    "widgets.exe",
    "widgetboard.exe",
    "systemsettings.exe",
    "systemsettingsbroker.exe",
    "control.exe",
    "peopleexperiencehost.exe",
    "shellhost.exe",
    "openwith.exe",  # "How do you want to open this file?" system dialog
    "taskmgr.exe",
    "windowsterminal.exe",
    "wt.exe",
    "openconsole.exe",
    # Vendor/GPU utilities — checking GPU stats or an overlay isn't a
    # meaningful "distraction" to guard against.
    "nvidia app.exe",
    "nvidiaapp.exe",
    "nvcplui.exe",
    "nvcontainer.exe",
    "nvidia share.exe",
    "nvsphelper64.exe",
    "geforceexperience.exe",
    "gpuview.exe",
    # Git for Windows' own bundled launchers (Git Bash / Git CMD / Git GUI
    # Start Menu shortcuts) — dev tooling, not a focus-breaker.
    "git-bash.exe",
    "git-cmd.exe",
    "git-gui.exe",
    "gitk.exe",
    # Built-in Windows utility apps and personal tooling — exempted by
    # explicit request, same as the git-bash entries above. PowerShell is
    # included here (rather than just "Developer PowerShell for VS" alone)
    # because that shortcut just launches the regular powershell.exe/pwsh.exe
    # binary with startup arguments; there's no separate "dev powershell" exe
    # to match on.
    "time.exe",  # Clock / Alarms & Clock
    "calculatorapp.exe",  # Calculator
    "notepad.exe",  # Notepad (classic and the newer Store version share this name)
    "snippingtool.exe",  # Snipping Tool
    "screensketch.exe",  # Snip & Sketch (older name for the same app)
    "powershell.exe",
    "pwsh.exe",
    # Own background app — has no visible window most of the time, so it
    # never shows up in the installed-apps picker (no Start Menu shortcut,
    # no MSIX package) for is_exempt() to be checked against in the first
    # place there; exempting it here is what actually stops it from getting
    # minimized/redirected by hard-lock enforcement on the rare occasion its
    # window does come to the foreground.
    "typesenselogger.exe",
    # Power Automate Desktop — process name guessed (not verified on this
    # machine); if it's still getting flagged, check Task Manager for its
    # actual process name and add it here instead/also.
    "pad.console.host.exe",
    "microsoft.flow.rpa.desktop.exe",
}

# Core macOS shell/system processes -- the darwin equivalent of the Windows
# set above. Without this, mac_os/enforcer_mac.py's hard/soft lock could
# fight Finder, Dock, or the menu bar/system UI process the moment any of
# them is on the blocklist by process-name coincidence (unlikely, but the
# Windows set exists for exactly this belt-and-suspenders reason -- a
# blocklisted process name should never accidentally catch the shell
# itself). Matched the same way as the Windows set: process_name.lower() in
# this set, via is_exempt() below -- kept as a separate constant (unioned
# into ALWAYS_ALLOWED_PROCESSES only on darwin) rather than merged into the
# Windows set outright, since these names would never collide with a real
# Windows process anyway, but keeping them apart documents which set
# protects which platform's shell.
_ALWAYS_ALLOWED_PROCESSES_MACOS = {
    "finder",
    "dock",
    "systemuiserver",
    "windowserver",
    "controlcenter",
    "notificationcenter",
    "spotlight",
    "coreservicesuiagent",
    "loginwindow",
    "universalcontrol",
    "screensaverengine",
}

if sys.platform == "darwin":
    ALWAYS_ALLOWED_PROCESSES = ALWAYS_ALLOWED_PROCESSES | _ALWAYS_ALLOWED_PROCESSES_MACOS


def _clean_entries(entries):
    """Strips surrounding whitespace from list entries. The API accepts
    entries that are non-empty only *after* stripping, so a padded name like
    " discord.exe" used to be stored verbatim and then never match."""
    return [e.strip() if isinstance(e, str) else e for e in (entries or [])]


def is_exempt(process_name, pid=None):
    """True for our own process (tray/popups) or core shell/system processes
    that must always remain usable — alt-tab, taskbar, wifi/time flyouts,
    the tray icon itself — no matter what the session blocklist says."""
    if pid is not None and pid == os.getpid():
        return True
    if process_name and process_name.lower() in ALWAYS_ALLOWED_PROCESSES:
        return True
    return False


def _save(stamp=True, at_least=None):
    """Writes session_state.json. `stamp` marks this as a change made here (the
    default); a state copied in from another computer passes stamp=False so it
    is not pushed straight back."""
    if stamp:
        _state["syncUpdatedAt"] = server_clock.next_stamp(at_least)
    _write_state_file()
    if stamp:
        for listener in list(_change_listeners):
            try:
                listener()
            except Exception:
                pass


def _write_state_file():
    # Write to a temp file and rename over the real one — _save() runs on
    # every violation and status tick, so a plain in-place write leaves a
    # wide window where killing the process mid-write truncates the file.
    # os.replace() is atomic on Windows, so a crash mid-save can never leave
    # session_state.json partially written.
    # private/ (gitignored, holds every real data file) won't exist yet on
    # a fresh clone.
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp_path = STATE_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(_state, f, indent=2)
    os.replace(tmp_path, STATE_PATH)


def _clean_guide(guide):
    """The who-set-this record kept with a session, or None. Anything that is not a dict, or has no usable name, is
    dropped; text is capped, so a damaged record can never put junk on a popup."""
    if not isinstance(guide, dict):
        return None
    name = guide.get("name")
    if not isinstance(name, str) or not name.strip():
        return None

    def text(key, limit=80):
        value = guide.get(key)
        return value[:limit] if isinstance(value, str) else None

    def names(key):
        value = guide.get(key)
        return [v[:400] for v in value[:600] if isinstance(v, str)] if isinstance(value, list) else None

    cleaned = {
        "kind": guide.get("kind") if guide.get("kind") in ("command", "block") else "command",
        "id": text("id", 80) or "", "name": name.strip()[:60], "commandId": text("commandId"),
        "classSessionId": text("classSessionId"), "className": text("className"), "own": bool(guide.get("own")),
    }
    minutes = guide.get("plannedMin")
    if isinstance(minutes, (int, float)) and not isinstance(minutes, bool) and 0 < minutes <= 1440:
        cleaned["plannedMin"] = minutes
    for key in ("blockIds", "baseAllow"):
        value = names(key)
        if value is not None:
            cleaned[key] = value
    return cleaned


def _load():
    global _state
    if not os.path.exists(STATE_PATH):
        return
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        # A corrupt/truncated file (e.g. from a crash mid-write before the
        # atomic-save fix above) must not crash the whole app at import
        # time — fall back to the in-memory defaults instead.
        return
    if not isinstance(data, dict):
        # Valid JSON that is not a session object (null, a list...) would make
        # update() raise at import and stop the whole app starting.
        return
    _state.update(data)
    _state["guide"] = _clean_guide(_state.get("guide"))
    if _state["isActive"] and not _state.get("sessionId"):
        _state["sessionId"] = uuid.uuid4().hex   # a session from before sessions had ids
    if _state["isActive"]:
        # An unblock granted by a Mac name ("Discord") used to leave the Windows spelling
        # ("Discord.exe") on the list. Honour every unblock already on record.
        granted = {process_aliases.canonical(e.get("process", "")) for e in _state.get("processBlocklistExceptions") or []
                   if isinstance(e, dict)}
        granted.discard("")
        if granted:
            _state["processBlocklist"] = [p for p in _state["processBlocklist"]
                                          if process_aliases.canonical(p) not in granted]


_load()


# The longest block a session (or a pomodoro's break) may be -- the same ceiling
# POST /session/start enforces. Anything bigger is a typo, and an absurd value
# overflows datetime arithmetic later (for a pomodoro break, in the middle of a
# status poll, long after the dialog that accepted it is gone).
MAX_DURATION_MINUTES = 1_000_000


def is_valid_duration(minutes):
    """True for a finite number of minutes in (0, MAX_DURATION_MINUTES]."""
    return (
        isinstance(minutes, (int, float))
        and not isinstance(minutes, bool)
        and math.isfinite(minutes)
        and 0 < minutes <= MAX_DURATION_MINUTES
    )


def start_session(
    duration_minutes,
    lock_mode,
    process_blocklist,
    domain_whitelist,
    source="manual",
    event_id=None,
    event_title=None,
    review_problem_name=None,
    review_subject_name=None,
    review_problem_id=None,
    is_burnout=False,
    blocked_browser_profiles=None,
    hide_taskbar_badges=False,
    stop_taskbar_flashing=False,
    guide=None,
    fated=False,
):
    # api_server.py's /session/start already validates this for the
    # network-facing path, but start_session() is also called in-process
    # (picker_dialogs.py, review_tab.py, tasks_tab.py, calendar_scheduler.py)
    # without going through that validation -- guard here too, at the
    # actual point the crash would happen (timedelta can't represent NaN
    # -- ValueError -- or Infinity/an enormous value -- OverflowError),
    # rather than relying on every caller to have already checked.
    if not is_valid_duration(duration_minutes):
        raise ValueError(
            f"duration_minutes must be a finite number from 0 to {MAX_DURATION_MINUTES}, got {duration_minutes!r}")

    with _lock:
        now = datetime.now()
        if _state["isActive"] and _state["isPaused"]:
            # A paused session isn't being worked on, so starting something
            # else shouldn't destroy it: set it aside (untouched, clock
            # frozen, no enforcement) and let it return once the new session
            # ends. Only one session can run at a time -- the new one runs,
            # the others just wait, however many there are.
            _park_current_locked(now)
        elif _state["isActive"]:
            # A session is already running (e.g. a calendar event fires
            # mid-way through a manual session, or two events overlap) —
            # the new session still wins outright rather than trying to
            # stack/queue lock types or reconcile the block/allow lists, but
            # the one being replaced must not just vanish. Finalize it to
            # history first, same as a normal end, so its violation
            # count/log and whichever lists it was actually running under
            # aren't silently discarded. Whatever is waiting keeps waiting.
            _finalize_to_history_locked(
                now,
                end_type="superseded",
                reason=f"Overwritten by a new {source} session starting.",
                restore_parked=False,
            )
        end_time = now + timedelta(minutes=duration_minutes)
        _state["isActive"] = True
        begin_enforcement_grace()
        _state["startTime"] = now.isoformat()
        _state["endTime"] = end_time.isoformat()
        _state["lockMode"] = lock_mode
        _state["processBlocklist"] = _clean_entries(process_blocklist)
        _state["domainWhitelist"] = _clean_entries(domain_whitelist)
        _state["violationCount"] = 0
        _state["violationLog"] = []
        _state["lastAcceptableProcess"] = None
        _state["domainWhitelistAdditions"] = []
        _state["processBlocklistExceptions"] = []
        _state["isPaused"] = False
        _state["pausedAt"] = None
        _state["frozenSecondsRemaining"] = None
        # Defaulted explicitly (rather than left over from whatever the
        # previous session was) so a plain manual start can never inherit a
        # stale "calendar-event" tag from before.
        _state["source"] = source
        _state["eventId"] = event_id
        _state["eventTitle"] = event_title
        _state["reviewProblemName"] = review_problem_name
        _state["reviewSubjectName"] = review_subject_name
        _state["reviewProblemId"] = review_problem_id
        _state["fated"] = bool(fated)
        _state["isBurnout"] = is_burnout
        _state["sessionId"] = uuid.uuid4().hex
        _state["endedSessionId"] = None
        _state["blockedBrowserProfiles"] = _clean_entries(blocked_browser_profiles)
        _state["hideTaskbarBadges"] = bool(hide_taskbar_badges)
        _state["stopTaskbarFlashing"] = bool(stop_taskbar_flashing)
        # A plain start_session() always means "not a pomodoro" -- explicitly
        # cleared rather than left over from whatever the previous session
        # was, same reasoning as the source/eventId resets above.
        _state["pomodoro"] = None
        _state["isBreak"] = False
        _state["guide"] = _clean_guide(guide)
        _state["carriedSeconds"] = 0
        _open_violation_index["process"] = None
        _open_violation_index["domain"] = None
        _join_waiting_review_locked(now)
        _join_earlier_locked(now)
        _save()
        state_events.bump()
    return get_status()


def set_end(end):
    """Moves the end of the running planned block, when its place in the plan changed."""
    with _lock:
        if not _state["isActive"] or _state["source"] != "plan" or _state["pomodoro"] is not None:
            return False
        _state["endTime"] = end.isoformat()
        if _state["isPaused"]:
            _state["frozenSecondsRemaining"] = max(0, int((end - datetime.now()).total_seconds()))
        _save()
        state_events.bump()
        return True


# who can have started a session that is a review: the plan, him or the bot on a task, or by name
BLOCK_SOURCES = ("plan", "task", "manual")


def is_review_block(session):
    """True for a session that is itself the review of a problem (the Review page times and finishes it), however it
    was started. Not the review page's own "review" sessions, which have their own path."""
    return session.get("reviewProblemId") is not None and session.get("source") in BLOCK_SOURCES


def is_block(session):
    """True for a session that is a block of work of its own: End asks how it went, and its time counts as the block's."""
    return session.get("source") == "plan" or is_review_block(session)


def set_review(problem):
    """Marks the running planned block as the review of this problem, so the Review page times and finishes it."""
    with _lock:
        if not _state["isActive"] or _state["source"] not in BLOCK_SOURCES or _state["reviewProblemId"] is not None:
            return False
        _state["reviewProblemId"] = problem["id"]
        _state["reviewProblemName"] = problem["name"]
        _state["reviewSubjectName"] = problem.get("subjectName")
        _join_waiting_review_locked(datetime.now())
        _save()
        state_events.bump()
        return True


def update_guide(guide):
    """Replaces the who-set-this record of the running session (a study block's set of blocks changed). A no-op when
    nothing is running or the running session was not set by a guide."""
    with _lock:
        if not _state["isActive"] or not _state.get("guide"):
            return
        _state["guide"] = _clean_guide(guide)
        _save()
        state_events.bump()


def start_pomodoro_session(
    focus_minutes,
    break_minutes,
    cycles,
    lock_mode,
    process_blocklist,
    domain_whitelist,
    source="manual",
    event_id=None,
    event_title=None,
    blocked_browser_profiles=None,
    hide_taskbar_badges=False,
    stop_taskbar_flashing=False,
):
    """Starts a Pomodoro-style session: `cycles` repetitions of a focus block
    (fully enforced, same as a plain start_session()) followed by a break
    block (isBreak=True, nothing enforced), auto-advancing between them as
    each block's own timer runs out -- see _advance_pomodoro_locked(), called
    from _get_status_locked()'s natural-expiry check. 5 cycles of 25+5 gives
    125 minutes of enforced focus time and 25 minutes of break, ending after
    the 5th break.

    Reuses start_session() for the first focus block (validation, the
    already-active-session supersede path, all the base fields) rather than
    duplicating that logic, then layers the pomodoro bookkeeping on top."""
    if not isinstance(cycles, int) or isinstance(cycles, bool) or cycles <= 0:
        raise ValueError(f"cycles must be a positive int, got {cycles!r}")
    if not is_valid_duration(break_minutes):
        raise ValueError(
            f"break_minutes must be a finite number from 0 to {MAX_DURATION_MINUTES}, got {break_minutes!r}")

    start_session(
        focus_minutes,
        lock_mode,
        process_blocklist,
        domain_whitelist,
        source=source,
        event_id=event_id,
        event_title=event_title,
        blocked_browser_profiles=blocked_browser_profiles,
        hide_taskbar_badges=hide_taskbar_badges,
        stop_taskbar_flashing=stop_taskbar_flashing,
    )
    with _lock:
        _state["pomodoro"] = {
            "focusMinutes": focus_minutes,
            "breakMinutes": break_minutes,
            "totalCycles": cycles,
            "currentCycle": 1,
            "phase": "focus",
        }
        _save()
        state_events.bump()
    return get_status()


def _advance_pomodoro_locked(now):
    """Flips the current pomodoro phase when its block's timer hits zero.
    Must be called with _lock held, only from _get_status_locked() (the one
    place that already detects a timer running out). focus -> break always
    just switches phase; break -> focus also advances currentCycle, or ends
    the whole session (like a normal natural end) once the last cycle's
    break is done."""
    pomo = _state["pomodoro"]
    if pomo["phase"] == "focus":
        pomo["phase"] = "break"
        _state["isBreak"] = True
        _state["endTime"] = (now + timedelta(minutes=pomo["breakMinutes"])).isoformat()
        # An independent review (running alongside this session rather than
        # driving it -- see review_store.py's module docstring) isn't
        # touched by this session's own pause/resume, so it would otherwise
        # keep counting straight through a break meant to be a break. Local
        # import: review_store doesn't import session_manager, so this
        # isn't circular, but keeping it local here matches this module's
        # existing convention (see end_session()'s daily_summary_store/
        # enforcer imports) of not adding an unconditional module-level
        # dependency from this fairly low-level module onto a specific
        # feature one.
        import review_store
        review_store.auto_pause_for_break()
        # A break isn't worked time -- tasks_store.worked_seconds() (and the
        # browser extension's identical computeActiveElapsedMs) both replay
        # these exact pause/resume markers out of violationLog to exclude
        # non-working spans from the tally, same mechanism a manual
        # pause_session() uses. Without this, a 5x(25+5) pomodoro would
        # credit 150 minutes of work instead of the 125 actually focused.
        _state["violationLog"].append({"kind": "pause", "timestamp": now.isoformat(), "pauseReason": "rest"})
        _pending_phase_change["value"] = {
            "phase": "break",
            "cycle": pomo["currentCycle"],
            "totalCycles": pomo["totalCycles"],
        }
        _save()
        state_events.bump()
        return

    import review_store

    if pomo["currentCycle"] >= pomo["totalCycles"]:
        _pending_natural_end["value"] = _finalize_to_history_locked(now, end_type="natural")
        # The whole pomodoro just ended (last cycle's break finishing). A review riding along was
        # paused for that break and STAYS paused: with no focus left it must not start counting again.
        return

    pomo["currentCycle"] += 1
    pomo["phase"] = "focus"
    _state["isBreak"] = False
    review_store.auto_resume_from_break()
    _state["endTime"] = (now + timedelta(minutes=pomo["focusMinutes"])).isoformat()
    _state["violationLog"].append({"kind": "resume", "timestamp": now.isoformat()})
    begin_enforcement_grace()
    _pending_phase_change["value"] = {
        "phase": "focus",
        "cycle": pomo["currentCycle"],
        "totalCycles": pomo["totalCycles"],
    }
    _save()
    state_events.bump()


# Right after a session starts, resumes or a pomodoro goes back to focus, apps that were already open get minimized
# over the next moments. Those are not violations: nothing is counted or announced while this lasts.
ENFORCEMENT_GRACE_SECONDS = 3.0
_grace_until = {"t": 0.0}


def begin_enforcement_grace():
    _grace_until["t"] = time.time() + ENFORCEMENT_GRACE_SECONDS if ENFORCEMENT_GRACE_SECONDS > 0 else 0.0


def in_enforcement_grace():
    return time.time() < _grace_until["t"]


def pop_pending_phase_change():
    with _lock:
        value = _pending_phase_change["value"]
        _pending_phase_change["value"] = None
        return value


def update_taskbar_quiet(hide_badges, stop_flashing):
    """Changes the running session's quiet-taskbar choices (a task edited
    while it runs). No-op when nothing is running."""
    with _lock:
        if not _state["isActive"]:
            return
        _state["hideTaskbarBadges"] = bool(hide_badges)
        _state["stopTaskbarFlashing"] = bool(stop_flashing)
        _save()
        state_events.bump()


def update_blocklist(process_blocklist, domain_whitelist, lock_mode=None, blocked_browser_profiles=None):
    """Replace the active session's block/allow lists (and, optionally, its
    lock mode) in-place, effective immediately -- lets a running session's
    rules be edited without ending and restarting it. lock_mode=None leaves
    the current mode untouched, so callers that only want to change the
    lists don't have to know/re-send it."""
    if lock_mode is not None and lock_mode not in ("soft", "hard"):
        raise ValueError(f"lock_mode must be 'soft', 'hard', or None, got {lock_mode!r}")
    with _lock:
        if not _state["isActive"]:
            return
        _state["processBlocklist"] = _clean_entries(process_blocklist)
        _state["domainWhitelist"] = _clean_entries(domain_whitelist)
        if blocked_browser_profiles is not None:      # None leaves the session's profiles as they are
            _state["blockedBrowserProfiles"] = _clean_entries(blocked_browser_profiles)
        if lock_mode is not None:
            _state["lockMode"] = lock_mode
        _save()
        state_events.bump()


def end_session(end_type="manual", reason=None):
    """Ends the session and returns its final status, including the full
    violationLog accumulated during the session — this is the one place a
    caller (e.g. the tray's "End Session") can see what happened before the
    counters reset for the next session. Also files the completed session
    into session_history.json (see _finalize_to_history_locked).

    end_type distinguishes how the session ended in history/UI: "manual" for
    a plain POST /session/end (e.g. from the browser extension), "nuclear"
    for the tray's "End Session (Nuclear)" button specifically, or "natural"
    for a session that just ran out its own clock (see get_status()). reason
    is the free-text explanation collected from the tray's nuclear-end
    dialog — None for every other end_type."""
    with _lock:
        result = _finalize_to_history_locked(datetime.now(), end_type=end_type, reason=reason)
    import daily_summary_store
    daily_summary_store.flush_through_yesterday()
    # Local import, same reasoning as daily_summary_store above -- enforcer
    # imports this module, so importing it back at module level here would
    # be circular. Reverts every taskbar-hover-preview suppression hard lock
    # applied this session (see enforcer._hide_taskbar_preview) -- without
    # this, a window it hid from Alt+Tab/taskbar preview stayed hidden
    # forever once the session ended, since that only otherwise got
    # reverted by the mid-session "Unblock" flow (restore_window_for_process).
    import enforcer
    enforcer.restore_all_taskbar_previews()
    return result


def _finalize_to_history_locked(now, end_type="natural", reason=None, restore_parked=True):
    """Records the current session into session_history.json and resets
    in-memory state for the next one. Must be called with _lock held.
    Shared by end_session() and get_status()'s natural-expiry path, so a
    session that just runs out the clock ends up in history exactly the same
    as one ended manually — otherwise most sessions would never get logged.

    A no-op (well, still resets state, but skips the history write) when
    there was no actual session running — e.g. the tray's "End Session" or
    POST /session/end called with nothing active. Without this guard, every
    redundant end call would file a phantom history entry with no start
    time."""
    was_active = _state["isActive"] or _state["startTime"] is not None

    # Close out any still-open violation before snapshotting violationLog --
    # otherwise a session that ends while a process/domain violation is
    # in-progress files a history entry whose last entry never gets
    # resolvedAt/durationSeconds, since nothing else ever revisits history
    # entries after this point.
    _resolve_open_violation_locked("process", now)
    _resolve_open_violation_locked("domain", now)

    summary_count = _state["violationCount"]
    summary_log = list(_state["violationLog"])
    lock_mode = _state["lockMode"]
    process_blocklist = list(_state["processBlocklist"])
    domain_whitelist = list(_state["domainWhitelist"])
    domain_whitelist_additions = list(_state["domainWhitelistAdditions"])
    process_blocklist_exceptions = list(_state["processBlocklistExceptions"])
    start_time = _state["startTime"]
    source = _state["source"]
    event_id = _state["eventId"]
    event_title = _state["eventTitle"]
    review_problem_name = _state["reviewProblemName"]
    review_subject_name = _state["reviewSubjectName"]
    # Snapshotted before the reset below clears _state["pomodoro"] to None --
    # otherwise a Pomodoro's whole multi-cycle run (see start_pomodoro_session
    # / _advance_pomodoro_locked) collapsed into one history entry
    # indistinguishable from a plain session that happened to get paused and
    # resumed a few times.
    pomodoro = dict(_state["pomodoro"]) if _state["pomodoro"] is not None else None
    session_id = _state.get("sessionId")
    guide = copy.deepcopy(_state.get("guide")) if _state.get("guide") else None
    fated = bool(_state.get("fated"))

    if was_active:
        entry = (
            {
                "startTime": start_time,
                "endTime": now.isoformat(),
                "endType": end_type,
                "reason": reason,
                "lockMode": lock_mode,
                "processBlocklist": process_blocklist,
                "domainWhitelist": domain_whitelist,
                "violationCount": summary_count,
                "violationLog": summary_log,
                "domainWhitelistAdditions": domain_whitelist_additions,
                "processBlocklistExceptions": process_blocklist_exceptions,
                "source": source,
                "eventId": event_id,
                "eventTitle": event_title,
                # get_status() has always returned these live (see
                # _get_status_locked below) -- they were just never carried
                # into the history entry itself, so a review session's
                # history/log entry showed no more than "manual", with no
                # way to tell which task/subject/problem it was.
                "reviewProblemName": review_problem_name,
                "reviewSubjectName": review_subject_name,
                "fated": fated,
                "pomodoro": pomodoro,
                "sessionId": session_id,
                "isBurnout": bool(_state.get("isBurnout")),
            }
        )
        if _state.get("carriedSeconds"):
            entry["carriedSeconds"] = _state["carriedSeconds"]
        if guide is not None:
            entry["guide"] = guide          # filed under who set it; absent for every ordinary session
        session_history.append_entry(entry)
        _score_pauses(session_id, start_time, now.isoformat(), summary_log,
                      burnout=bool(_state.get("isBurnout")), source=source)

    _state["isActive"] = False
    _state["startTime"] = None
    _state["endTime"] = None
    _state["violationCount"] = 0
    _state["violationLog"] = []
    _state["lastAcceptableProcess"] = None
    _state["domainWhitelistAdditions"] = []
    _state["processBlocklistExceptions"] = []
    _state["isPaused"] = False
    _state["pausedAt"] = None
    _state["frozenSecondsRemaining"] = None
    # Reset back to "manual" here (not just at the next start_session()) so a
    # GET /status polled in the gap between this session ending and the next
    # one starting never reports a stale calendar-event tag for a session
    # that's no longer running.
    _state["source"] = "manual"
    _state["eventId"] = None
    _state["eventTitle"] = None
    _state["reviewProblemName"] = None
    _state["reviewSubjectName"] = None
    _state["reviewProblemId"] = None
    _state["fated"] = False
    _state["isBurnout"] = False
    _state["sessionId"] = None
    if was_active:
        _state["endedSessionId"] = session_id
    _state["blockedBrowserProfiles"] = []
    _state["hideTaskbarBadges"] = False
    _state["stopTaskbarFlashing"] = False
    _state["pomodoro"] = None
    _state["isBreak"] = False
    _state["guide"] = None
    _state["carriedSeconds"] = 0
    _open_violation_index["process"] = None
    _open_violation_index["domain"] = None
    if restore_parked and _state.get("parkedSessions"):
        _restore_parked_locked()
    _save()
    state_events.bump()

    if pomodoro is not None and end_type not in ("manual", "natural"):
        # Replaced by another session while on a break: the review follows the new session. A manual end
        # or the natural end leaves it paused -- no focus is left to count.
        import review_store
        review_store.auto_resume_from_break()

    return {
        "isActive": False,
        "secondsRemaining": 0,
        "endType": end_type,
        "reason": reason,
        "lockMode": lock_mode,
        "processBlocklist": process_blocklist,
        "domainWhitelist": domain_whitelist,
        "violationCount": summary_count,
        "lastAcceptableProcess": None,
        "violationLog": summary_log,
        "domainWhitelistAdditions": domain_whitelist_additions,
        "processBlocklistExceptions": process_blocklist_exceptions,
        "source": source,
        "eventId": event_id,
        "eventTitle": event_title,
        "pomodoro": pomodoro,
    }


def get_status():
    with _lock:
        return _get_status_locked()


# The name a "first attempt" timer is filed under. A first attempt is the
# first go at a brand-new problem, so there is nothing to "review" yet: every
# screen and the extension call it just "First attempt".
FIRST_ATTEMPT_NAME = "First attempt"
CARRIED = "carried into the same review"


def is_first_attempt(session):
    """True for a session (live, waiting, or a history entry) that is timing the
    first attempt at a new problem rather than reviewing an existing one."""
    return bool(session) and (
        session.get("source") == "review"
        and session.get("reviewProblemName") == FIRST_ATTEMPT_NAME
        and session.get("reviewProblemId") is None
    )


def _get_status_locked():
    """Body of get_status(), for callers (pause_session()/resume_session())
    that already hold _lock — _lock isn't reentrant, so get_status() itself
    can't be called from inside another with _lock: block."""
    seconds_remaining = 0
    if _state["isActive"] and _state["isPaused"] and _state["source"] == "plan" and _state["endTime"]:
        # A planned block ends at its clock time, paused or not: pausing shortens it.
        end_time = datetime.fromisoformat(_state["endTime"])
        seconds_remaining = max(0, int((end_time - datetime.now()).total_seconds()))
        if seconds_remaining == 0:
            _pending_natural_end["value"] = _finalize_to_history_locked(end_time, end_type="natural")
            if _state["isActive"] and _state["isPaused"]:
                seconds_remaining = _state["frozenSecondsRemaining"] or 0
    elif _state["isActive"] and _state["isPaused"]:
        # Timer is frozen — return the exact value it was frozen at instead
        # of recomputing from endTime, and never self-finalize a "natural
        # end" while paused (the deadline math below is the only thing that
        # can fire that, and it's skipped entirely here).
        seconds_remaining = _state["frozenSecondsRemaining"] or 0
    elif _state["isActive"] and _state["endTime"]:
        end_time = datetime.fromisoformat(_state["endTime"])
        seconds_remaining = max(0, int((end_time - datetime.now()).total_seconds()))
        if seconds_remaining == 0:
            if _state["pomodoro"] is not None:
                _advance_pomodoro_locked(end_time)
                if _state["isActive"]:
                    new_end_time = datetime.fromisoformat(_state["endTime"])
                    seconds_remaining = max(0, int((new_end_time - datetime.now()).total_seconds()))
            else:
                _pending_natural_end["value"] = _finalize_to_history_locked(end_time, end_type="natural")
                if _state["isActive"] and _state["isPaused"]:
                    # A waiting session just came back (paused): report its
                    # frozen time, not the 0 the expired one ran out at.
                    seconds_remaining = _state["frozenSecondsRemaining"] or 0
    return {
        "isActive": _state["isActive"],
        "isPaused": _state["isPaused"],
        "startTime": _state["startTime"],
        "endTime": _state["endTime"],
        "secondsRemaining": seconds_remaining,
        "lockMode": _state["lockMode"],
        "processBlocklist": list(_state["processBlocklist"]),
        "domainWhitelist": list(_state["domainWhitelist"]),
        "violationCount": _state["violationCount"],
        "violationLog": list(_state["violationLog"]),
        "lastAcceptableProcess": _state["lastAcceptableProcess"],
        "domainWhitelistAdditions": list(_state["domainWhitelistAdditions"]),
        "processBlocklistExceptions": list(_state["processBlocklistExceptions"]),
        "source": _state["source"],
        "eventId": _state["eventId"],
        "eventTitle": _state["eventTitle"],
        "reviewProblemName": _state["reviewProblemName"],
        "reviewSubjectName": _state["reviewSubjectName"],
        "reviewProblemId": _state["reviewProblemId"],
        "fated": bool(_state.get("fated")),
        "isFirstAttempt": is_first_attempt(_state),
        "isBurnout": _state["isBurnout"],
        "sessionId": _state.get("sessionId"),
        "blockedBrowserProfiles": list(_state["blockedBrowserProfiles"]),
        "hideTaskbarBadges": bool(_state.get("hideTaskbarBadges")),
        "stopTaskbarFlashing": bool(_state.get("stopTaskbarFlashing")),
        "isBreak": _state["isBreak"],
        "guide": copy.deepcopy(_state.get("guide")),
        "carriedSeconds": _state.get("carriedSeconds", 0),
        "pomodoro": dict(_state["pomodoro"]) if _state["pomodoro"] is not None else None,
        "parkedSessions": _parked_summaries_locked(),
        # The one that comes back next (kept for older readers of /status).
        "parkedSession": (_parked_summaries_locked() or [None])[0],
    }


# --- sharing the running session with another computer (see sync_live.py) ---

def local_stamp():
    """When the state last changed here (cloud time), or None."""
    with _lock:
        return _state.get("syncUpdatedAt")


def export_live_state():
    """A copy of the whole state -- running session and every waiting one -- for
    the other computer, minus what only makes sense on this one."""
    with _lock:
        if _state["isActive"] and not _state.get("sessionId"):
            _state["sessionId"] = uuid.uuid4().hex
            _save()
        snapshot = copy.deepcopy(_state)
    for holder in [snapshot] + list(snapshot.get("parkedSessions") or []):
        for key in _LOCAL_ONLY_KEYS:
            holder[key] = copy.deepcopy(_DEFAULT_STATE[key])
    return snapshot


def _clean_remote_session(data, allow_park_id=False):
    """The fields of `data` that look like what a session holds, or None if it
    is not a dict. Anything unknown or of the wrong type is dropped, so a
    damaged or hand-edited cloud record cannot put junk into the live state."""
    if not isinstance(data, dict):
        return None
    clean = {}
    for key, default in _DEFAULT_STATE.items():
        if key in ("syncUpdatedAt", "parkedSessions") or key in _LOCAL_ONLY_KEYS or key not in data:
            continue
        value = data[key]
        if isinstance(default, bool):
            ok = isinstance(value, bool)
        elif isinstance(default, str):
            ok = isinstance(value, str)
        elif isinstance(default, int):
            ok = isinstance(value, int) and not isinstance(value, bool)
        elif isinstance(default, list):
            ok = isinstance(value, list)
        else:  # defaults of None: a time, a name, an id, or a small dict
            ok = value is None or (isinstance(value, (str, int, float, dict)) and not isinstance(value, bool))
        if not ok:
            continue
        if key in ("processBlocklist", "domainWhitelist", "domainWhitelistAdditions", "processBlocklistExceptions"):
            value = _clean_entries(value) if all(isinstance(v, str) for v in value) else []
        elif key == "violationLog":
            value = [v for v in value if isinstance(v, dict)]
        elif key == "guide":
            value = _clean_guide(value)
        clean[key] = copy.deepcopy(value)
    if allow_park_id:
        clean["parkId"] = data["parkId"] if isinstance(data.get("parkId"), str) else uuid.uuid4().hex
    return clean


def _clean_remote_state(data):
    clean = _clean_remote_session(data)
    if clean is None:
        return None
    parked = []
    for entry in (data.get("parkedSessions") if isinstance(data.get("parkedSessions"), list) else []):
        cleaned = _clean_remote_session(entry, allow_park_id=True)
        if cleaned is not None and cleaned.get("startTime"):
            parked.append({**copy.deepcopy(_DEFAULT_STATE), **cleaned})
            for key in ("parkedSessions", "syncUpdatedAt"):
                parked[-1].pop(key, None)
    clean["parkedSessions"] = parked
    return clean


def _ended_here_locked(session_id):
    """True when this computer's history already holds a finished session with this id."""
    if not session_id:
        return False
    try:
        return any(session_history.entry_id(e) == session_id
                   for e in session_history.load_all(include_beside=True, include_merged=True))
    except Exception:
        return False


def _started_before(remote_start, local_start, margin_seconds=60):
    """True when the remote session began clearly (over a minute) before ours. Two computers' clocks
    differ by a little, so starts close together are not ordered by this."""
    try:
        return (datetime.fromisoformat(local_start) - datetime.fromisoformat(remote_start)).total_seconds() > margin_seconds
    except (TypeError, ValueError):
        return False


def apply_remote_state(remote, remote_stamp):
    """Takes the state another computer shared, if it is newer than ours.
    Returns "applied", "ignored" (not newer, or unusable) or "kept-local".

    Two computers can each start a different session while apart. A newer
    remote session replaces ours (ours is filed as superseded, like any
    session another one overrides). A newer remote "nothing running" does NOT
    end a session the other computer never knew about: ours is kept and
    re-stamped so it becomes the shared truth."""
    clean = _clean_remote_state(remote)
    if clean is None or server_clock.parse(remote_stamp) is None:
        return "ignored"
    with _lock:
        if not server_clock.is_newer(remote_stamp, _state.get("syncUpdatedAt")):
            return "ignored"
        local_active = bool(_state["isActive"])
        remote_active = bool(clean.get("isActive"))
        local_id = _state.get("sessionId")
        parked_ids = {p.get("sessionId") for p in _state.get("parkedSessions") or [] if p.get("sessionId")}
        # The other computer ended the session in front of us: it names it as ended, or (older builds that
        # lost that name) it is now running one of the sessions we have parked underneath. Either way its
        # state is the truth, even though the session it brought back started earlier than ours.
        ended_ours = bool(local_active and local_id) and (
            clean.get("endedSessionId") == local_id
            or (remote_active and clean.get("sessionId") in parked_ids)
        )
        same_session = clean.get("sessionId") == local_id or ended_ours or (
            not remote_active and clean.get("endedSessionId") == local_id
        )
        different_session = not same_session
        if remote_active and different_session and (
                _ended_here_locked(clean.get("sessionId"))
                or (local_active and _started_before(clean.get("startTime"), _state.get("startTime")))):
            # A session this computer already ended, or one that began before ours, is a stale
            # copy (the other computer kept running it and its newer stamp won). It must not
            # replace the session in front of the person.
            if local_active:
                _save(at_least=remote_stamp)
                return "kept-local"
            return "ignored"
        if local_active and different_session and not remote_active:
            _save(at_least=remote_stamp)
            return "kept-local"
        if local_active and different_session and remote_active:
            _finalize_to_history_locked(
                datetime.now(), end_type="superseded",
                reason="Replaced by a session started on another computer.", restore_parked=False,
            )
        fresh = copy.deepcopy(_DEFAULT_STATE)
        fresh.update(clean)
        for key in _LOCAL_ONLY_KEYS:
            fresh[key] = _state[key]
        fresh["syncUpdatedAt"] = remote_stamp
        _state.clear()
        _state.update(fresh)
        _open_violation_index["process"] = None
        _open_violation_index["domain"] = None
        _save(stamp=False)
        state_events.bump()
    return "applied"


def _snapshot_current_locked():
    return copy.deepcopy({k: v for k, v in _state.items() if k not in ("parkedSessions", "syncUpdatedAt")})


def _park_current_locked(now):
    """Sets the current (paused) session aside. Must hold _lock."""
    _resolve_open_violation_locked("process", now)
    _resolve_open_violation_locked("domain", now)
    snapshot = _snapshot_current_locked()
    snapshot["parkId"] = uuid.uuid4().hex
    _state.setdefault("parkedSessions", []).append(snapshot)
    _open_violation_index["process"] = None
    _open_violation_index["domain"] = None


def _take_parked_locked(park_id=None):
    """Removes and returns a waiting session: the one with this parkId, or
    (no id) the one that came back next -- the most recently set aside."""
    parked = _state.get("parkedSessions") or []
    if not parked:
        return None
    if park_id is None:
        return parked.pop()
    for index, entry in enumerate(parked):
        if entry.get("parkId") == park_id:
            return parked.pop(index)
    return None


def _install_session_locked(entry):
    entry = {k: v for k, v in entry.items() if k != "parkId"}
    _state.update(entry)
    _open_violation_index["process"] = None
    _open_violation_index["domain"] = None


def _restore_parked_locked():
    """Brings the most recently set-aside session back as the current one,
    still paused. Must hold _lock, with no session currently active."""
    entry = _take_parked_locked()
    if entry is not None:
        ended = _state.get("endedSessionId")
        _install_session_locked(entry)
        # The parked copy carries its own (old) endedSessionId. Keep the one that was just ended, so the
        # other computer learns its current session is over instead of seeing an older session come back.
        _state["endedSessionId"] = ended


def _parked_summaries_locked():
    """What other code (UI, /status, the extension) may know about the
    waiting sessions, in the order they come back (next first)."""
    summaries = []
    for parked in reversed(_state.get("parkedSessions") or []):
        summaries.append({
            "parkId": parked.get("parkId"),
            "startTime": parked["startTime"],
            "endTime": parked["endTime"],
            "secondsRemaining": parked["frozenSecondsRemaining"] or 0,
            "lockMode": parked["lockMode"],
            "processBlocklist": list(parked["processBlocklist"]),
            "domainWhitelist": list(parked["domainWhitelist"]),
            "violationLog": list(parked["violationLog"]),
            "source": parked["source"],
            "eventId": parked["eventId"],
            "eventTitle": parked["eventTitle"],
            "reviewProblemName": parked["reviewProblemName"],
            "reviewSubjectName": parked["reviewSubjectName"],
            "reviewProblemId": parked["reviewProblemId"],
            "isFirstAttempt": is_first_attempt(parked),
            "isBurnout": parked["isBurnout"],
            "carriedSeconds": parked.get("carriedSeconds", 0),
            "isBreak": parked["isBreak"],
            "pomodoro": dict(parked["pomodoro"]) if parked["pomodoro"] is not None else None,
        })
    return summaries


def _end_parked_locked(park_id, end_type, reason):
    """end_parked_session() for a caller that already holds _lock."""
    entry = _take_parked_locked(park_id)
    if entry is None:
        return None
    now = datetime.now()
    current = _snapshot_current_locked()
    open_indexes = dict(_open_violation_index)
    _install_session_locked(entry)
    result = _finalize_to_history_locked(now, end_type=end_type, reason=reason, restore_parked=False)
    _state.update(current)
    _open_violation_index.update(open_indexes)
    _save()
    return result


def _join_waiting_review_locked(now):
    """The same review started again while it was waiting is one review: the waiting one is filed into
    history, so its time stays on the day it was spent, and that time goes on this session's clock."""
    problem_id = _state.get("reviewProblemId")
    if problem_id is None:
        return
    import tasks_store
    for parked in [p for p in _state.get("parkedSessions") or [] if p.get("reviewProblemId") == problem_id]:
        worked = tasks_store.worked_seconds(parked["startTime"], now.isoformat(), parked.get("violationLog"))
        worked += parked.get("carriedSeconds", 0)
        _state["violationCount"] += int(parked.get("violationCount") or 0)      # its own entry is not shown
        _end_parked_locked(parked.get("parkId"), "manual", CARRIED)
        _state["carriedSeconds"] = _state.get("carriedSeconds", 0) + worked


def _own_time(pieces):
    """Without the ones whose time already travels on in a later one's carriedSeconds."""
    return [e for e in pieces if e.get("reason") != CARRIED]


def _thing(session):
    """What a session was on, "" when it says too little to join it with another."""
    name = session.get("reviewProblemName")
    if name == FIRST_ATTEMPT_NAME:
        return ""
    name = name or re.sub(r"^.*\breview:\s*", "", session.get("eventTitle") or "", flags=re.I)
    return "" if name.strip().lower() in ("", "focus", "focus session") else name.strip().lower()


def _gaps_left_out(pieces, then):
    """The violation logs of ended pieces as one, with the time between them (and up to `then`) counted as not worked."""
    log = []
    for entry, following in zip(pieces, [p["startTime"] for p in pieces[1:]] + [then]):
        log += copy.deepcopy(entry.get("violationLog") or [])
        if following is None or following > entry["endTime"]:
            log.append({"kind": "pause", "timestamp": entry["endTime"], "pauseReason": "aside"})
            if following is not None:
                log.append({"kind": "resume", "timestamp": following})
    return log


def _join_earlier_locked(now):
    """Caller holds _lock. Going back to the same thing later the same day is the same session, not another one: today's
    ended pieces of it become the start of this one. A review already logged today was finished, so it stays apart."""
    thing = _thing(_state)
    if not thing or _state.get("guide") or _state.get("pomodoro"):
        return
    today = now.strftime("%Y-%m-%d")
    pieces = sorted((e for e in session_history.load_all()
                     if str(e.get("startTime", "")).startswith(today) and e.get("endTime") and not e.get("guide")
                     and _thing(e) == thing and e.get("sessionId") != _state["sessionId"]), key=lambda e: e["startTime"])
    if not pieces:
        return
    if _state.get("reviewProblemId"):
        import review_store
        if any(str(s.get("finishedAt", "")).startswith(today) for s in review_store.list_sessions(_state["reviewProblemId"])):
            return
    timed = _own_time(pieces)
    if timed:
        _state["violationLog"] = _gaps_left_out(timed, _state["startTime"]) + _state["violationLog"]
        _state["startTime"] = timed[0]["startTime"]
    _state["violationCount"] += sum(int(e.get("violationCount") or 0) for e in pieces)
    _state["carriedSeconds"] = _state.get("carriedSeconds", 0) + sum(e.get("carriedSeconds", 0) for e in timed)
    for entry in pieces:
        session_history.update_entry(session_history.entry_id(entry), {"merged": True})


def join_current(now=None):
    """Joins today's earlier pieces into the running session, which carries on as it is."""
    with _lock:
        if not _state["isActive"]:
            return
        _join_earlier_locked(now or datetime.now())
        _save()
    state_events.bump()


def reopen_session(name, now=None):
    """Today's ended sessions of one thing, joined into one and put back paused, as if it had never been ended.
    The pieces stay on file marked "merged" (so the other computer learns of it) and no longer show or count.
    Raises ValueError when there is nothing to bring back or something else is running."""
    now = now or datetime.now()
    wanted = " ".join(str(name).lower().split())
    today = now.strftime("%Y-%m-%d")
    found = sorted((e for e in session_history.load_all()
                    if str(e.get("startTime", "")).startswith(today) and e.get("endTime") and wanted
                    and wanted in f"{e.get('reviewProblemName') or ''} | {e.get('eventTitle') or ''}".lower()),
                   key=lambda e: e["startTime"])
    if not found:
        raise ValueError(f"no session of {name} ended today")
    things = {e.get("reviewProblemName") or e.get("eventTitle") for e in found}
    if len(things) > 1:
        raise ValueError("that matches more than one thing: " + ", ".join(sorted(map(str, things))))
    timed = _own_time(found) or found
    log = _gaps_left_out(timed, None)
    last = timed[-1]
    problem_name = last.get("reviewProblemName")
    problem_id = None
    if problem_name and problem_name != FIRST_ATTEMPT_NAME:
        import review_store
        same = [p for t in review_store.list_topics() for p in review_store.list_problems(t["id"], due_only=False)
                if p["name"] == problem_name]
        problem_id = same[0]["id"] if len(same) == 1 else None
    with _lock:
        if _state["isActive"]:
            if not _state["isPaused"]:
                raise ValueError("a session is running: pause or end it first")
            _park_current_locked(now)
        state = copy.deepcopy(_DEFAULT_STATE)
        del state["parkedSessions"]
        _state.update(state)
        _state.update({
            "isActive": True, "isPaused": True, "startTime": timed[0]["startTime"],
            "endTime": (now + timedelta(hours=8)).isoformat(), "pausedAt": last["endTime"],
            "frozenSecondsRemaining": 8 * 3600, "lockMode": last.get("lockMode") or "hard",
            "processBlocklist": list(last.get("processBlocklist") or []),
            "domainWhitelist": list(last.get("domainWhitelist") or []),
            "violationCount": sum(int(e.get("violationCount") or 0) for e in found), "violationLog": log,
            # a review has a stopwatch, not a deadline: the block these came from is over
            "source": "review" if problem_name else last.get("source") or "manual",
            "eventId": last.get("eventId"), "eventTitle": last.get("eventTitle"),
            "reviewProblemName": problem_name, "reviewSubjectName": last.get("reviewSubjectName"),
            "reviewProblemId": problem_id, "carriedSeconds": sum(e.get("carriedSeconds", 0) for e in timed),
            "sessionId": uuid.uuid4().hex,
        })
        _save()
    for entry in found:
        session_history.update_entry(session_history.entry_id(entry), {"merged": True})
    state_events.bump()
    return get_status()


def end_parked_session(park_id=None, end_type="manual", reason=None):
    """Ends a waiting session (filing it into history) while the running one
    carries on untouched. park_id picks which; without it, the one that would
    come back next. Returns its final summary, or None if there's no such one."""
    with _lock:
        result = _end_parked_locked(park_id, end_type, reason)
        if result is None:
            return None
    state_events.bump()
    return result


def swap_with_parked(park_id=None):
    """Trades places with a waiting session (park_id, or the one that would
    come back next): the running one is paused and set aside, and the chosen
    one resumes. Still only one running at a time. No-op when nothing is
    waiting, or when the current session has nothing left to freeze (its clock
    already hit zero)."""
    with _lock:
        if not _state["isActive"] or not _state.get("parkedSessions"):
            return _get_status_locked()
        if park_id is not None and not any(e.get("parkId") == park_id for e in _state["parkedSessions"]):
            return _get_status_locked()
        now = datetime.now()
        if not _state["isPaused"]:
            end_time = datetime.fromisoformat(_state["endTime"])
            remaining = int((end_time - now).total_seconds())
            if remaining <= 0:
                return _get_status_locked()
            _state["isPaused"] = True
            _state["pausedAt"] = now.isoformat()
            _state["frozenSecondsRemaining"] = remaining
            if not _state["isBreak"]:
                _state["violationLog"].append({"kind": "pause", "timestamp": now.isoformat(), "pauseReason": "rest"})
        _resolve_open_violation_locked("process", now)
        _resolve_open_violation_locked("domain", now)
        chosen = _take_parked_locked(park_id)
        current = _snapshot_current_locked()
        current["parkId"] = uuid.uuid4().hex
        _state["parkedSessions"].append(current)
        _install_session_locked(chosen)
        # Resume the one that just came to the front, exactly as
        # resume_session() would.
        if _state["source"] != "plan":          # a planned block keeps its clock end, as when it is resumed
            _state["endTime"] = (now + timedelta(seconds=_state["frozenSecondsRemaining"] or 0)).isoformat()
        _state["isPaused"] = False
        _state["pausedAt"] = None
        _state["frozenSecondsRemaining"] = None
        if not _state["isBreak"]:
            _state["violationLog"].append({"kind": "resume", "timestamp": now.isoformat()})
        _save()
        status = _get_status_locked()
    state_events.bump()
    return status


def pause_session(reason=None, note=None, minutes=None):
    """Freezes the countdown only — isActive, lockMode, blocklists, and
    violation tracking are all untouched, so lock enforcement keeps working
    exactly as before while paused. Idempotent: no active session, or a
    session that's already paused, just returns the current status unchanged.

    The frozen secondsRemaining is computed once here and stored, rather than
    just remembering pausedAt, so get_status() can return the exact same
    number on every poll without redoing "now vs endTime" math that would
    have to account for the pause itself.

    `reason` is what the pause is for (see pause_budget). Left out, the pause counts against the budget."""
    with _lock:
        if not _state["isActive"] or _state["isPaused"]:
            return _get_status_locked()

        now = datetime.now()
        end_time = datetime.fromisoformat(_state["endTime"])
        seconds_remaining = max(0, int((end_time - now).total_seconds()))

        if seconds_remaining == 0:
            # The timer already ran out -- this call raced the natural-expiry
            # check in _get_status_locked() (only that path self-finalizes,
            # and it's skipped entirely once isPaused is True). Let that same
            # path handle the expiry instead of pausing, which avoids leaving
            # the session stuck forever as "active + paused + 0s remaining":
            # nothing would ever un-stick it, since finalization never runs
            # while paused. For a plain session that finalizes it; for a
            # pomodoro it advances to the next phase rather than ending the
            # whole multi-cycle run early, and the pause then applies to
            # that new phase.
            _get_status_locked()
            if not _state["isActive"] or _state["isPaused"]:
                return _get_status_locked()
            end_time = datetime.fromisoformat(_state["endTime"])
            seconds_remaining = max(0, int((end_time - now).total_seconds()))
            if seconds_remaining == 0:
                return _get_status_locked()

        _state["isPaused"] = True
        _state["pausedAt"] = now.isoformat()
        _state["frozenSecondsRemaining"] = seconds_remaining
        # A pomodoro break already logged its own "pause" marker when it
        # began -- worked-time replay must keep treating the whole break as
        # not worked, so no extra markers while isBreak.
        if not _state["isBreak"]:
            _state["violationLog"].append(
                {"kind": "pause", "timestamp": now.isoformat(), "pauseReason": reason or None,
                 **({"pauseNote": note} if note else {}),
                 **({"pauseMinutes": int(minutes)} if reason == "long_break" and minutes else {})})
        _save()
        state_events.bump()
        import review_store
        review_store.auto_pause_for_break()      # a review riding beside this session pauses with it
        return _get_status_locked()


_break_told = set()          # pause markers already told "your break is up" (once each)


def pop_break_over(now=None):
    """Minutes of the long break that has just run out, once per pause, else None. Polled by the tracker so
    a toast can ask "still on break?"; the time after it counts against the budget."""
    with _lock:
        if not _state["isActive"] or not _state["isPaused"]:
            return None
        marker = next((m for m in reversed(_state["violationLog"]) if m.get("kind") == "pause"), None)
        if not marker or marker.get("pauseReason") != "long_break" or not marker.get("pauseMinutes"):
            return None
        stamp = marker.get("timestamp")
        started = datetime.fromisoformat(stamp)
        if stamp in _break_told or (now or datetime.now()) < started + timedelta(minutes=int(marker["pauseMinutes"])):
            return None
        _break_told.add(stamp)
        return int(marker["pauseMinutes"])


_pending_label = {"value": None}


def _settle_undecided_pause_locked(now):
    """A pause made with "decide later" ends now: a short one is simply called a break; a longer one is queued so
    the user can say what it was (pop_pending_label). Must hold _lock."""
    import pause_budget
    marker = next((m for m in reversed(_state["violationLog"]) if m.get("kind") in ("pause", "resume")), None)
    if not marker or marker.get("kind") != "pause" or marker.get("pauseReason") != "later":
        return
    seconds = max(0, int((now - datetime.fromisoformat(marker["timestamp"])).total_seconds()))
    if seconds < pause_budget.LATER_AUTO_SECONDS:
        marker["pauseReason"] = "break"
    else:
        _pending_label["value"] = {"timestamp": marker["timestamp"], "seconds": seconds}


def pop_pending_label():
    """{"timestamp", "seconds"} of the pause that just ended and still needs a reason, once; else None."""
    with _lock:
        value = _pending_label["value"]
        _pending_label["value"] = None
        return value


def label_pause(timestamp, reason):
    """Sets what a pause (found by its marker's timestamp) was for, in the running session. False when no such
    pause is there or the reason is not one the picker offers."""
    import pause_budget
    if reason not in pause_budget.REASONS or reason in ("later", "long_break"):
        return False
    with _lock:
        for marker in _state["violationLog"]:
            if marker.get("kind") == "pause" and marker.get("timestamp") == timestamp:
                marker["pauseReason"] = reason
                _save()
                state_events.bump()
                return True
    return False


def resume_session():
    """Resumes the countdown from exactly the secondsRemaining it was frozen
    at — shifts endTime forward by however long the pause lasted, rather than
    recomputing from the original start time, so the pause duration never
    counts against the timer. Idempotent: no active session, or a session
    that isn't paused, just returns the current status unchanged."""
    with _lock:
        if not _state["isActive"] or not _state["isPaused"]:
            return _get_status_locked()

        now = datetime.now()
        frozen_remaining = _state["frozenSecondsRemaining"] or 0
        if _state["source"] != "plan":      # a planned block keeps its clock end
            _state["endTime"] = (now + timedelta(seconds=frozen_remaining)).isoformat()
        elif _state["endTime"] and datetime.fromisoformat(_state["endTime"]) <= now:
            _get_status_locked()            # its time is over: end it instead
            return _get_status_locked()
        _state["isPaused"] = False
        _state["pausedAt"] = None
        _state["frozenSecondsRemaining"] = None
        if not _state["isBreak"]:
            begin_enforcement_grace()
            _settle_undecided_pause_locked(now)
            _state["violationLog"].append({"kind": "resume", "timestamp": now.isoformat()})
            import review_store
            review_store.auto_resume_from_break()   # ...and resumes with it (not mid-break: the break still pauses it)
        _save()
        state_events.bump()
        return _get_status_locked()


def _score_pauses(session_id, start_iso, end_iso, log, burnout=False, source=None):
    """Escape pauses past the budget cost points, once per session (the event key is the session id)."""
    try:
        import pause_budget
        import score_store
        result = pause_budget.summarize({"violationLog": log, "startTime": start_iso, "endTime": end_iso,
                                         "isBurnout": burnout, "source": source})
        if result["cost"] and session_id:
            minutes = round(result["escape_seconds"] / 60)
            score_store.add_event(f"pause:{session_id}", datetime.fromisoformat(end_iso).date(), "pauses",
                                  -result["cost"], f"{minutes} min of pauses to look at other things")
    except Exception:
        pass


def pop_pending_natural_end():
    """Returns (and clears) the summary queued by get_status() the last time
    it self-finalized an expired session, or None if no natural end is
    pending. Meant to be polled once per window_tracker tick."""
    with _lock:
        summary = _pending_natural_end["value"]
        _pending_natural_end["value"] = None
    if summary is not None:
        import daily_summary_store
        daily_summary_store.flush_through_yesterday()
        import enforcer
        enforcer.restore_all_taskbar_previews()
    return summary


def is_blocked(process_name):
    """Checks process_name against processBlocklist — this is what the
    desktop app's own window-polling loop uses. The browser extension is
    expected to read domainWhitelist from GET /status itself and apply its
    own tab-matching logic; this module doesn't interpret domains."""
    if not process_name:
        return False
    with _lock:
        blocklist_lower = [p.lower() for p in _state["processBlocklist"]]
        if process_name.lower() in blocklist_lower:
            return True
        # Same app, other OS's spelling ("chrome.exe" vs "Google Chrome") --
        # see process_aliases.py.
        key = process_aliases.canonical(process_name)
        return any(process_aliases.canonical(p) == key for p in _state["processBlocklist"])


def _profile_of(aumi, process_name):
    """Whether this browser profile belongs to the app named, as "Chrome", "chrome.exe" or "Google Chrome"."""
    name = str(process_name).lower().removesuffix(".exe").split()
    browser = aumi.split(".")[0].lower()
    return bool(name) and browser.endswith(name[-1]) and name[-1] in ("chrome", "edge", "msedge")


def has_blocked_profile(process_name):
    with _lock:
        return any(_profile_of(a, process_name) for a in _state["blockedBrowserProfiles"])


def is_blocked_browser_profile(aumi):
    """Checks a Chrome/Edge window's AppUserModelID (see
    enforcer.get_window_aumi) against blockedBrowserProfiles -- the
    per-profile counterpart to is_blocked()'s per-process-name check. Exact
    match, not case-folded: AUMIs are opaque identifiers Chrome assigns
    itself, not user-typed process names, so there's no reason to expect
    (or paper over) a casing mismatch here."""
    if not aumi:
        return False
    with _lock:
        return aumi in _state["blockedBrowserProfiles"]


def _resolve_open_violation_locked(kind, now):
    """Closes out the most recent unresolved violation of the given kind
    ("process" / "domain"), filling in resolvedAt/durationSeconds. Must be
    called with _lock held. A no-op if there's nothing open — record_violation
    calls this before opening its own new entry, so switching straight from
    one distraction to another (blocklisted app A -> blocklisted app B, with
    no acceptable app in between) still closes A's entry: its duration is
    "how long you stayed on that one" rather than "time until back on
    track", which is the only sensible definition once B has already
    started."""
    index = _open_violation_index.get(kind)
    if index is None:
        return
    _open_violation_index[kind] = None
    if index >= len(_state["violationLog"]):
        return
    entry = _state["violationLog"][index]
    if entry.get("resolvedAt") is not None:
        return
    start = datetime.fromisoformat(entry["timestamp"])
    entry["resolvedAt"] = now.isoformat()
    entry["durationSeconds"] = max(0, int((now - start).total_seconds()))


def record_acceptable(process_name):
    """Called when the foreground app is NOT on processBlocklist — resolves
    any open *process* violation (switching to an allowed app is what "back
    on track" means for this kind; it says nothing about the browser's active
    tab, which is tracked/resolved independently via resolve_domain_violation)."""
    with _lock:
        now = datetime.now()
        had_open_violation = _open_violation_index["process"] is not None
        _resolve_open_violation_locked("process", now)
        changed = had_open_violation or _state["lastAcceptableProcess"] != process_name
        _state["lastAcceptableProcess"] = process_name
        # This is called on every poll tick (every 1.5s) for as long as the
        # user stays on an allowed app — without this guard, a whole session
        # spent on-task would rewrite session_state.json to disk nonstop for
        # no reason, since nothing here actually changed after the first tick.
        if changed:
            _save()


def record_violation(process_name):
    """Logs one process-blocklist violation. Always records -- deduping
    which real-world events are even worth calling this for is the
    caller's job (see enforcer.record_violation_deduped(), the single
    shared choke point window_tracker.py's poll loop and enforcer.py's
    instant WinEvent hook both now route through so the same physical
    violation can't reach here twice). This function itself stays a plain
    "log one" primitive rather than trying to dedup on its own, since
    tests and any future caller legitimately need to record two genuinely
    separate violations back-to-back."""
    with _lock:
        if not _state["isActive"]:
            # The window-polling loop only calls this after seeing
            # isActive=True on the very same status snapshot, but this is
            # still reachable with a stale/in-flight call racing a session
            # end — recording a violation against already-reset state would
            # inflate violationCount/violationLog for the idle period until
            # the next session's start_session() call happens to wipe it.
            return _state["violationCount"]
        now = datetime.now()
        _resolve_open_violation_locked("process", now)
        _state["violationCount"] += 1
        _state["violationLog"].append(
            {
                "kind": "process",
                "process": process_name,
                "timestamp": now.isoformat(),
                "lockMode": _state["lockMode"],
                "resolvedAt": None,
                "durationSeconds": None,
            }
        )
        _open_violation_index["process"] = len(_state["violationLog"]) - 1
        _save()
        return _state["violationCount"]


def record_domain_violation(url):
    """Same violationCount/violationLog the process-based record_violation()
    uses, for a violation reported by the browser extension (a domain not on
    domainWhitelist) instead of this app's own window-polling loop."""
    with _lock:
        if not _state["isActive"]:
            # Reachable when the browser extension's POST /violation lands
            # just after a session ends (network latency racing the end) —
            # see record_violation()'s matching guard for why this must not
            # apply against already-reset state.
            return _state["violationCount"]
        now = datetime.now()
        _resolve_open_violation_locked("domain", now)
        _state["violationCount"] += 1
        _state["violationLog"].append(
            {
                "kind": "domain",
                "url": url,
                "timestamp": now.isoformat(),
                "lockMode": _state["lockMode"],
                "resolvedAt": None,
                "durationSeconds": None,
            }
        )
        _open_violation_index["domain"] = len(_state["violationLog"]) - 1
        _save()
        return _state["violationCount"]


def resolve_domain_violation():
    """Called when the browser extension reports the active tab is back on
    an allowed domain — closes out any open domain violation the same way
    record_acceptable() does for process violations. Nothing to resolve is
    not an error (e.g. the extension pinging this with no prior violation)."""
    with _lock:
        _resolve_open_violation_locked("domain", datetime.now())
        _save()


def add_domain_to_whitelist(domain, reason, plan=None, minutes=None):
    """Adds domain to domainWhitelist mid-session (e.g. via POST
    /whitelist/domains/add) and logs why in domainWhitelistAdditions — the
    audit trail of every site let in outside the original allow list picked
    at session start. Takes effect immediately: the browser extension
    re-reads domainWhitelist from GET /status on every tab check, so there's
    no need to restart the session for the unblock to apply.

    Skips the append (but still logs the addition) if domain is already on
    the allow list, case-insensitive — same "don't grow the list with
    duplicates" behavior as the rest of this module's list handling.

    Returns (None, None) if no session is active. This is checked here,
    inside the same lock as the actual write, rather than leaving it to
    callers to check is_active() beforehand — a session can end (naturally,
    nuclear, or via another request) in the gap between a caller's own
    is_active() check and this call actually running (e.g. while a user is
    still typing a reason in a dialog). Without this atomic check, that race
    would silently apply the addition to already-reset state: since
    domainWhitelist itself isn't cleared until the next start_session(),
    the addition (and its audit-log entry) would end up misattributed to
    whatever session starts next instead of the one the user meant it for."""
    with _lock:
        if not _state["isActive"]:
            return None, None
        if _state.get("guide"):
            # A session a guide set: only the guide opens more sites (the student asks them); a
            # site added here would also undo the guide's deny list.
            return None, None
        now = datetime.now()
        existing_lower = {d.lower() for d in _state["domainWhitelist"]}
        if domain.lower() not in existing_lower:
            _state["domainWhitelist"].append(domain)

        addition = {
            "domain": domain,
            "reason": reason,
            "timestamp": now.isoformat(),
        }
        if plan:
            addition.update(plan=plan, minutes=minutes)
        _state["domainWhitelistAdditions"].append(addition)
        _save()
        return list(_state["domainWhitelist"]), addition


def remove_process_from_blocklist(process_name, reason, plan=None, minutes=None):
    """Removes process_name from processBlocklist mid-session (e.g. via the
    lock overlay's "Unblock" button on a violation, or the "Pick Apps to
    Blocklist" picker's own remove flow, opened while a session is already
    running) and logs why in processBlocklistExceptions — the audit trail of
    every app let through despite being on the original blocklist picked at
    session start. Takes effect immediately: is_blocked() and the
    window-polling loop both read processBlocklist straight off this same
    in-memory state, so there's no need to restart the session for the
    unblock to apply.

    Skips the actual removal (but still logs the exception) if process_name
    isn't on the blocklist to begin with, case-insensitive.

    Returns (None, None) if no session is active — see add_domain_to_whitelist()
    for why this is checked atomically inside the lock rather than by callers
    beforehand."""
    with _lock:
        if not _state["isActive"]:
            return None, None
        now = datetime.now()
        # Blocking matches by app (process_aliases), so unblocking must too: "Discord" on a Mac has to
        # remove the "Discord.exe" a Windows computer put on the list, or the app stays blocked.
        wanted = process_aliases.canonical(process_name)
        _state["processBlocklist"] = [
            p for p in _state["processBlocklist"]
            if p.lower() != process_name.lower() and process_aliases.canonical(p) != wanted
        ]
        # A browser can also be blocked by its profile ("Chrome", "MSEdge.Profile 1"): those go with it.
        _state["blockedBrowserProfiles"] = [a for a in _state["blockedBrowserProfiles"] if not _profile_of(a, process_name)]

        exception_entry = {
            "process": process_name,
            "reason": reason,
            "timestamp": now.isoformat(),
        }
        if plan:
            exception_entry.update(plan=plan, minutes=minutes)
        _state["processBlocklistExceptions"].append(exception_entry)
        _save()
        return list(_state["processBlocklist"]), exception_entry


def get_lock_mode():
    with _lock:
        return _state["lockMode"]


def get_last_acceptable_process():
    with _lock:
        return _state["lastAcceptableProcess"]


def is_active():
    with _lock:
        return _state["isActive"]
