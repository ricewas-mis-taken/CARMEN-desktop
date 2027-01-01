"""Shared fixtures. Every test that touches session_manager/config/
session_history must use the isolate_state fixture — those modules write to
hardcoded paths inside the repo (session_state.json, config.json,
session_history.json), not an injectable temp dir, so tests redirect those
module-level path constants to a pytest tmp_path instead, to guarantee real
user data is never touched by a test run."""
import copy

import pytest

import calendar_store
import config
import device_id
import enforcer
import review_store
import board_store
import taskbar_quiet
import tasks_store
import auth_manager
import sync_client
import sync_cloud
import sync_live
import sync_photos
import quicknote_store
import scribe_store
import score_store
import screentime_store
import session_history
import session_manager
import sync_trigger


@pytest.fixture(autouse=True)
def isolate_planner_chat(tmp_path, monkeypatch):
    """Every Today page reads and writes the chat file, and shows appointments."""
    import schedule_inbox
    monkeypatch.setattr(schedule_inbox, "CACHE_PATH", str(tmp_path / "planner_chat" / "entries.json"))
    monkeypatch.setattr(schedule_inbox, "LINK_PATH", str(tmp_path / "planner_chat" / "link.json"))
    import planner_chat
    monkeypatch.setattr(planner_chat, "STATE_PATH", str(tmp_path / "planner_chat" / "chat.json"))
    monkeypatch.setattr(planner_chat, "listener", None)
    import hands
    monkeypatch.setattr(hands, "SETTINGS", str(tmp_path / "planner_chat" / "hands.json"))
    monkeypatch.setattr(hands, "_worker", None)
    import quick

    def no_claude(*a, **k):
        raise RuntimeError("no Claude in tests")
    monkeypatch.setattr(quick, "_live", {})
    import facts
    monkeypatch.setattr(facts, "_get", no_claude)
    monkeypatch.setattr(quick, "RULES_PATH", str(tmp_path / "planner_chat" / "quick_rules.txt"))
    monkeypatch.setattr(quick, "warm", no_claude)
    import later
    monkeypatch.setattr(later, "STATE_PATH", str(tmp_path / "planner_chat" / "later.json"))
    import voice
    monkeypatch.setattr(voice, "SETTINGS", str(tmp_path / "planner_chat" / "voice.json"))
    monkeypatch.setattr(voice, "FOLDER", str(tmp_path / "planner_chat" / "voice"))
    monkeypatch.setattr(voice, "_worker", None)


@pytest.fixture(autouse=True)
def disable_sync_trigger(monkeypatch):
    """sync_trigger.note_change() (Phase 4 Part 1, push-on-change) is now
    called from many tasks_store/board_store/calendar_store/review_store
    write paths. Without this, any test exercising those write paths
    would hit auth_manager.is_logged_in() -- which can reach the real
    Windows Credential Manager (and, on a cache miss, real Supabase) --
    during an ordinary automated test run. No-op it globally; tests that
    specifically exercise sync_trigger's own debounce/enable/disable
    behavior override this themselves."""
    monkeypatch.setattr(sync_trigger, "note_change", lambda: None)


class _NullNotifier:
    """Stands in for WinRT's ToastNotifier so the REAL show_toast() code runs
    in tests but nothing ever appears on the owner's screen."""

    def __init__(self):
        self.shown = []

    def show(self, toast):
        self.shown.append(toast)


@pytest.fixture(autouse=True)
def no_real_toasts(monkeypatch):
    """A scheduler test that fires an event start used to call the real
    calendar_toast.show_toast -- an "Exam is starting now." desktop
    notification on the owner's screen every time the suite ran. Tests that
    want to inspect toasts set their own _notifier and win (they run after)."""
    try:
        import calendar_toast
    except Exception:
        yield
        return
    if hasattr(calendar_toast, "_notifier"):
        monkeypatch.setattr(calendar_toast, "_notifier", _NullNotifier())
    yield


@pytest.fixture(autouse=True)
def no_real_installed_app_scans(monkeypatch):
    """The Qt pickers/editors call installed_apps.list_installed_apps(), which
    walks the Start Menu and shells out to PowerShell -- a slow, real scan of
    the machine the suite runs on, repeated in a dozen tests. Default to an
    empty list; tests that care patch their own."""
    try:
        import installed_apps
    except Exception:
        return
    if hasattr(installed_apps, "list_installed_apps"):
        monkeypatch.setattr(installed_apps, "list_installed_apps", lambda: [])


@pytest.fixture(autouse=True)
def isolate_real_data_paths(tmp_path_factory, monkeypatch):
    """Safety net: every module whose data file path is a module-level
    constant defaulting to <repo>/private/... is pointed at a throwaway dir
    for EVERY test, so a test that forgets its own isolation fixture can no
    longer create or mutate the real calendar.db, screentime.json,
    config.json, device_id.txt or active_review.json (running the suite in
    the owner's real checkout used to write phantom discord.exe screen time
    into the real screentime.json, among other things). Tests that need a
    specific location still override these with their own monkeypatch --
    those run after this autouse fixture."""
    base = tmp_path_factory.mktemp("isolated_private")
    monkeypatch.setattr(config, "CONFIG_PATH", str(base / "config.json"))
    monkeypatch.setattr(screentime_store, "STATE_PATH", str(base / "screentime.json"))
    monkeypatch.setattr(screentime_store, "_data", {})
    monkeypatch.setattr(screentime_store, "REMOTE_PATH", str(base / "screentime_remote.json"))
    monkeypatch.setattr(screentime_store, "_remote", None)
    monkeypatch.setattr(device_id, "DEVICE_ID_PATH", str(base / "device_id.txt"))
    monkeypatch.setattr(device_id, "_cached_id", None)
    import voice
    monkeypatch.setattr(voice, "SPOKEN", str(base / "spoken.json"))
    monkeypatch.setattr(calendar_store, "DB_PATH", str(base / "calendar.db"))
    monkeypatch.setattr(calendar_store, "_conn", None)
    monkeypatch.setattr(review_store, "_schema_ready", False)
    monkeypatch.setattr(review_store, "_active_sessions", {})
    monkeypatch.setattr(review_store, "_active_sessions_loaded", True)
    monkeypatch.setattr(review_store, "_review_stamp", None)
    monkeypatch.setattr(review_store, "_ended_token", None)
    monkeypatch.setattr(review_store, "_last_saved_tokens", set())
    monkeypatch.setattr(review_store, "ACTIVE_SESSION_PATH", str(base / "active_review.json"))
    monkeypatch.setattr(review_store, "_parked_reviews", {})
    monkeypatch.setattr(review_store, "_parked_loaded", True)
    # An in-memory first-attempt snapshot (and a pending pause request for it) must not leak
    # from one test into the next either.
    monkeypatch.setattr(review_store, "_first_attempt", None)
    monkeypatch.setattr(review_store, "_first_attempt_request", None)
    monkeypatch.setattr(review_store, "PHOTOS_DIR", str(base / "review_photos"))
    # sync_client's account-owner marker and watermark: a test that calls
    # sync_now() without isolating them used to write a fake user id into the
    # real private/sync_owner.txt, which would then lock the real app out of
    # its own account.
    monkeypatch.setattr(sync_client, "SYNC_OWNER_PATH", str(base / "sync_owner.txt"))
    monkeypatch.setattr(sync_client, "LAST_SYNC_PATH", str(base / "last_sync.txt"))
    monkeypatch.setattr(sync_client, "_cached_last_sync", None)
    monkeypatch.setattr(sync_client, "PULL_CURSOR_PATH", str(base / "pull_cursor.txt"))
    monkeypatch.setattr(sync_live, "CURSOR_PATH", str(base / "live_cursor.txt"))
    monkeypatch.setattr(sync_live, "HISTORY_PUSHED_PATH", str(base / "live_history_pushed.txt"))
    monkeypatch.setattr(sync_live, "LIVE_PUSHED_PATH", str(base / "live_state_pushed.txt"))
    monkeypatch.setattr(sync_live, "REVIEW_PUSHED_PATH", str(base / "live_review_pushed.txt"))
    monkeypatch.setattr(sync_live, "SCREENTIME_PUSHED_PATH", str(base / "live_screentime_pushed.json"))
    monkeypatch.setattr(sync_live, "SETTINGS_PUSHED_PATH", str(base / "live_settings_pushed.txt"))
    monkeypatch.setattr(sync_live, "QUICKNOTE_PUSHED_PATH", str(base / "live_quicknote_pushed.txt"))
    monkeypatch.setattr(quicknote_store, "PATH", str(base / "quicknote.json"))
    monkeypatch.setattr(scribe_store, "PATH", str(base / "scribe.json"))
    monkeypatch.setattr(score_store, "PATH", str(base / "score.json"))
    monkeypatch.setattr(scribe_store, "IMAGES_DIR", str(base / "scribe_images"))
    monkeypatch.setattr(scribe_store, "STAMP_PATH", str(base / "scribe_stamp.txt"))
    monkeypatch.setattr(sync_live, "SCRIBE_PUSHED_PATH", str(base / "live_scribe_pushed.txt"))
    monkeypatch.setattr(taskbar_quiet, "SAVED_PATH", str(base / "taskbar_quiet_saved.json"))
    monkeypatch.setattr(taskbar_quiet, "LEGACY_PATHS", [str(base / "taskbar_quiet_saved.json"), str(base / "taskbar_quiet_user.json")])
    monkeypatch.setattr(taskbar_quiet, "PENDING_PATH", str(base / "taskbar_quiet_pending.json"))
    monkeypatch.setattr(taskbar_quiet, "_run_script", lambda want, save_path=None: None)
    monkeypatch.setattr(taskbar_quiet, "_spawn", lambda fn: fn())
    monkeypatch.setattr(taskbar_quiet, "_next_attempt", 0.0)
    monkeypatch.setattr(sync_live, "_last_screentime_push", 0.0)
    # A fixed fake project, so no test can ever reach the real Supabase URL
    # from private/.env even if it forgets to mock the transport.
    monkeypatch.setattr(auth_manager, "SUPABASE_URL", "https://test-project.supabase.co")
    monkeypatch.setattr(auth_manager, "SUPABASE_PUBLISHABLE_KEY", "test-publishable-key")
    monkeypatch.setattr(sync_photos, "_uploaded", None)
    monkeypatch.setattr(sync_photos, "UPLOADED_PATH", str(base / "uploaded_photos.json"))
    monkeypatch.setattr(sync_cloud, "_verified", False)
    monkeypatch.setattr(sync_photos, "_missing_until", {})
    monkeypatch.setattr(tasks_store, "TASKS_PATH", str(base / "tasks.json"))
    monkeypatch.setattr(board_store, "BOARD_PATH", str(base / "board.json"))
    monkeypatch.setattr(board_store, "PHOTOS_DIR", str(base / "board_photos"))
    yield


@pytest.fixture
def isolate_config(tmp_path, monkeypatch):
    """config.json lives at a hardcoded path -- redirect it so a test that
    touches config.py, directly or indirectly (e.g. api_server.py's
    _require_token calling config.get_api_token()), never touches the real
    file or generates a real apiToken into it."""
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    yield


@pytest.fixture
def isolate_state(isolate_config, tmp_path, monkeypatch):
    monkeypatch.setattr(session_manager, "STATE_PATH", str(tmp_path / "session_state.json"))
    monkeypatch.setattr(session_history, "HISTORY_PATH", str(tmp_path / "session_history.json"))

    # session_manager._state is a module-level dict mutated in place across
    # the whole process's life -- reset it to a clean default so one test's
    # session doesn't leak into the next.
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
        "hideTaskbarBadges": False,
        "stopTaskbarFlashing": False,
        "pomodoro": None,
        "isBreak": False,
        "parkedSessions": [],
    }
    monkeypatch.setattr(session_manager, "_state", copy.deepcopy(fresh_state))
    monkeypatch.setattr(session_manager, "_open_violation_index", {"process": None, "domain": None})
    monkeypatch.setattr(session_manager, "_pending_natural_end", {"value": None})
    monkeypatch.setattr(session_manager, "_pending_phase_change", {"value": None})

    # enforcer.record_violation_deduped()'s own cross-path cooldown registry
    # is module-level, real-wall-clock-keyed state too -- without resetting
    # it here, one test recording a violation for "discord.exe" (the common
    # example process name across these tests) can silently suppress another
    # test's own violation a few seconds later in the same run, since
    # nothing else ever clears it between tests.
    monkeypatch.setattr(enforcer, "_last_recorded_violation", {})

    yield


@pytest.fixture
def isolate_calendar_db(tmp_path, monkeypatch):
    """calendar_store.py caches its sqlite3 connection in a module-level
    _conn global -- redirecting DB_PATH alone isn't enough, since a
    connection opened against the real calendar.db in an earlier test (or
    an earlier run within this process) would still be reused. Reset both
    so every test gets a fresh, isolated on-disk database."""
    monkeypatch.setattr(calendar_store, "DB_PATH", str(tmp_path / "calendar.db"))
    monkeypatch.setattr(calendar_store, "_conn", None)
    monkeypatch.setattr(device_id, "DEVICE_ID_PATH", str(tmp_path / "device_id.txt"))
    monkeypatch.setattr(device_id, "_cached_id", None)
    yield


@pytest.fixture
def isolate_review_db(isolate_calendar_db, tmp_path, monkeypatch):
    """review_store.py shares calendar_store's connection (see its module
    docstring) rather than opening one of its own, so isolating it also
    means resetting review_store's own module-level state: _schema_ready
    (or the fresh calendar.db from isolate_calendar_db would never get its
    review_* tables created) and _active_sessions (in-memory start/finish
    tracking, which must not leak between tests). _active_sessions_loaded
    is forced True so _ensure_active_sessions_loaded() never attempts a
    real disk read even on the first test in a fresh process; redirecting
    ACTIVE_SESSION_PATH too is defense in depth in case anything ever saves."""
    monkeypatch.setattr(review_store, "_schema_ready", False)
    monkeypatch.setattr(review_store, "_active_sessions", {})
    monkeypatch.setattr(review_store, "_active_sessions_loaded", True)
    monkeypatch.setattr(review_store, "_review_stamp", None)
    monkeypatch.setattr(review_store, "_ended_token", None)
    monkeypatch.setattr(review_store, "_last_saved_tokens", set())
    monkeypatch.setattr(review_store, "ACTIVE_SESSION_PATH", str(tmp_path / "active_review.json"))
    monkeypatch.setattr(review_store, "_parked_reviews", {})
    monkeypatch.setattr(review_store, "_parked_loaded", True)
    # An in-memory first-attempt snapshot (and a pending pause request for it) must not leak
    # from one test into the next either.
    monkeypatch.setattr(review_store, "_first_attempt", None)
    monkeypatch.setattr(review_store, "_first_attempt_request", None)
    monkeypatch.setattr(review_store, "PHOTOS_DIR", str(tmp_path / "review_photos"))
    yield


@pytest.fixture(autouse=True)
def _someone_is_at_the_computer(monkeypatch):
    """Screen time only counts while there is input; tests must not depend on how long the machine sat idle."""
    import activity
    monkeypatch.setattr(activity, "idle_seconds", lambda: 0.0)


@pytest.fixture(autouse=True)
def no_enforcement_grace(monkeypatch):
    """Real sessions ignore apps for a few seconds as they begin (see session_manager.begin_enforcement_grace);
    tests that start a session and enforce at once must not wait for it. test_enforcement_grace turns it on."""
    import session_manager
    monkeypatch.setattr(session_manager, "ENFORCEMENT_GRACE_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def forget_listeners_after_each_test(monkeypatch):
    """A tab left over from one test must not react to the next one's data (it once started a session)."""
    import config, review_store, session_manager
    for module in (config, review_store, session_manager):
        monkeypatch.setattr(module, "_change_listeners", list(module._change_listeners))


@pytest.fixture(autouse=True)
def stop_leftover_review_timers():
    """A review banner left over from one test keeps ticking, and takes over the next test's session."""
    yield
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        return
    for widget in QApplication.allWidgets():
        if type(widget).__module__ == "qt_ui.review_tab":
            for timer in widget.findChildren(QTimer):
                timer.stop()
