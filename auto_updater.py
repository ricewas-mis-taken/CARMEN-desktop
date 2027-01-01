"""Keeps the installed app in sync with the git remote without anyone
having to remember to `git pull` and relaunch by hand.

Carmen Focus is launched via autostart.py's registry entry on every login,
not run from a terminal someone is watching -- so "pull the latest code"
has to happen on its own. Once a minute, this checks whether origin/<branch>
has moved past the local HEAD; if the working tree is clean and the update
is a plain fast-forward, it pulls and triggers a full process restart (via
os.execv in main.py) so the freshly-pulled code actually takes effect. The restart waits until
the user has been idle for two minutes, so it never closes the app mid-use.

Skips quietly (retrying next minute) on a dirty working tree, a diverged
history that isn't a fast-forward, or any git/network failure -- this must
never crash the polling/enforcement threads it runs alongside.
"""
import os
import sys
import subprocess
import threading

from calendar_log import logger

CHECK_INTERVAL_SECONDS = 60
REPO_ROOT = os.path.dirname(os.path.abspath(__file__))

_restart_requested = threading.Event()

# The last failure message logged. The check runs every minute, so a fetch that
# keeps failing the same way (the branch was deleted on the remote, or there is no
# network) wrote one identical warning a minute -- 17,000 lines of
# private/calendar_errors.log. Only a new message is logged; success resets it.
_last_failure = None


def _log_failure_once(message):
    global _last_failure
    if message != _last_failure:
        _last_failure = message
        logger.warning("auto_updater: %s", message)


def restart_was_requested():
    return _restart_requested.is_set()


_CREATE_NO_WINDOW = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def _run_git(*args):
    try:
        return subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        # A slow or dead network is an ordinary failed fetch, not a crash report every minute.
        return subprocess.CompletedProcess(["git", *args], 1, "", f"git {args[0]} timed out")


def _current_branch():
    result = _run_git("rev-parse", "--abbrev-ref", "HEAD")
    branch = result.stdout.strip()
    if result.returncode != 0 or not branch or branch == "HEAD":
        # Detached HEAD (e.g. checked out to a specific commit/tag) has no
        # upstream branch to fast-forward onto.
        return None
    return branch


def _check_and_pull(pull=True):
    branch = _current_branch()
    if branch is None:
        return False

    fetch = _run_git("fetch", "origin", branch)
    if fetch.returncode != 0:
        _log_failure_once(f"git fetch failed: {fetch.stderr.strip()}")
        return False
    global _last_failure
    _last_failure = None

    local = _run_git("rev-parse", "HEAD")
    remote = _run_git("rev-parse", f"origin/{branch}")
    if local.returncode != 0 or remote.returncode != 0 or local.stdout.strip() == remote.stdout.strip():
        return False  # already up to date (or couldn't tell -- treat the same, safe)

    # origin already contained in HEAD means local is *ahead* (unpushed
    # commits), not behind -- `pull --ff-only` would succeed as a no-op
    # ("Already up to date") and be mistaken for a real update, restarting
    # the app every minute forever.
    ahead = _run_git("merge-base", "--is-ancestor", f"origin/{branch}", "HEAD")
    if ahead.returncode == 0:
        return False

    # Only edits to files git already tracks count as "dirty". An untracked file
    # (a key, a note, a scratch file) used to block every update forever, and
    # `pull --ff-only` already refuses by itself if it would overwrite one.
    status = _run_git("status", "--porcelain", "--untracked-files=no")
    if status.stdout.strip():
        logger.info("auto_updater: update available on origin/%s but working tree is dirty -- skipping", branch)
        return False

    if not pull:
        return True                         # only asked whether an update is waiting
    pulled = _run_git("pull", "--ff-only", "origin", branch)
    if pulled.returncode != 0:
        _log_failure_once(f"git pull --ff-only failed: {pulled.stderr.strip()}")
        return False

    logger.info("auto_updater: pulled update on %s, restarting", branch)
    return True


def update_waiting():
    """True when origin has commits this copy lacks and they can be applied cleanly (nothing is pulled)."""
    return _check_and_pull(pull=False)


def pull_now():
    """Pulls the waiting update. True when the code on disk changed."""
    return _check_and_pull(pull=True)


def problem():
    """After pull_now() said False: why, in his words. "" when the newest version is already on disk, because someone else
    (Claude, or he himself with git) pulled it a moment earlier."""
    if _last_failure:
        return "GitHub couldn't be reached" if "fetch failed" in _last_failure else _last_failure.removeprefix("git pull --ff-only failed: ")[:200]
    branch = _current_branch()
    if branch is None:
        return "Carmen's folder isn't on a branch"
    if _run_git("merge-base", "--is-ancestor", f"origin/{branch}", "HEAD").returncode == 0:
        return ""
    edited = [line[3:] for line in _run_git("status", "--porcelain", "--untracked-files=no").stdout.splitlines()]
    return f"{', '.join(edited[:3])} in Carmen's folder has edits that aren't saved to git" if edited else "the update could not be pulled"


IDLE_BEFORE_RESTART_SECONDS = 120


def user_idle_seconds():
    """Seconds since the last key press or mouse move anywhere on this computer, or None when it
    cannot be told (neither Windows nor a Mac). The restart waits on this so an update never closes the app
    while you are using it."""
    if sys.platform == "darwin":
        try:
            from Quartz import (CGEventSourceSecondsSinceLastEventType, kCGEventSourceStateCombinedSessionState,
                                kCGAnyInputEventType)
            return float(CGEventSourceSecondsSinceLastEventType(
                kCGEventSourceStateCombinedSessionState, kCGAnyInputEventType))
        except Exception:
            return None
    if os.name != "nt":
        return None
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0
    except Exception:
        return None


def safe_to_restart():
    idle = user_idle_seconds()
    return idle is None or idle >= IDLE_BEFORE_RESTART_SECONDS


def _loop(stop_event, on_update_ready):
    pulled = False
    while not stop_event.wait(CHECK_INTERVAL_SECONDS):
        try:
            if not pulled:
                pulled = _check_and_pull()
                if pulled:
                    logger.info("auto_updater: update pulled; restarting once you have been idle %ss",
                                IDLE_BEFORE_RESTART_SECONDS)
            if pulled and safe_to_restart():
                _restart_requested.set()
                on_update_ready()
                return
        except Exception:
            logger.exception("auto_updater check failed")


def start(stop_event, on_update_ready):
    """on_update_ready() is called, from this background thread, the moment
    an update has actually been pulled -- main.py wires it to the same
    graceful-quit path as the tray's Quit button, then re-execs the process
    once the Qt event loop exits (see restart_was_requested())."""
    thread = threading.Thread(target=_loop, args=(stop_event, on_update_ready), daemon=True)
    thread.start()
    return thread
