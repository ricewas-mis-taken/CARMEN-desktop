"""Starts focus sessions from a study plan in a synced folder.

The folder (normally a Google Drive folder) holds files named plan-YYYY-MM-DD-HHMM.json;
the newest name for today wins:

    {"date": "2027-01-04",
     "blocks": [{"id": "calc", "title": "Calc", "todo": "Bonus 11", "start": "16:30",
                 "end": "17:20", "sites": ["desmos.com"], "apps": ["code.exe"]}]}

Off until private/plan_folder.txt names the folder. Warns 5 min, 1 min, 30 s and 15 s
ahead, then starts a hard lock with the saved lists, plus whatever that block allows.
It never replaces a session that is already running, and a block starts only once.
"""
import json
import logging
import os
import re
from datetime import datetime

import paths

FOLDER_FILE = paths.private_path("plan_folder.txt")
STATE_PATH = paths.private_path("plan_inbox_state.json")
POLL_SECONDS = 1
SUMMARY_SECONDS = 30
WARNINGS = ((300, "5 minutes"), (60, "1 minute"), (30, "30 seconds"), (15, "15 seconds"))
MAX_BLOCK_MINUTES = 180
MAX_BLOCKS = 12
MAX_FILE_BYTES = 64 * 1024
_NAME = re.compile(r"^plan-(\d{4}-\d{2}-\d{2})-(\d{4})\.json$")

logger = logging.getLogger(__name__)
_warned = {}   # per block: which warnings have gone out


def plan_folder():
    try:
        with open(FOLDER_FILE, encoding="utf-8-sig") as f:
            folder = f.read().strip().strip('"')
    except (OSError, UnicodeError):
        return None
    return folder if folder and os.path.isdir(folder) else None


def _names(value):
    if not isinstance(value, list):
        return []
    return [v.strip()[:200] for v in value if isinstance(v, str) and v.strip()][:30]


def _parse_block(raw, day):
    if not isinstance(raw, dict):
        return None
    try:
        start = datetime.strptime(f"{day} {raw['start']}", "%Y-%m-%d %H:%M")
        end = datetime.strptime(f"{day} {raw['end']}", "%Y-%m-%d %H:%M")
    except (KeyError, ValueError):
        return None
    if not 0 < (end - start).total_seconds() <= MAX_BLOCK_MINUTES * 60:
        return None
    title = str(raw.get("title") or "Study block")[:80]
    return {"id": str(raw.get("id") or f"{raw['start']}-{title}")[:120],
            "title": title, "start": start, "end": end, "todo": str(raw.get("todo") or "")[:500],
            "sites": _names(raw.get("sites")), "apps": _names(raw.get("apps"))}


def load_blocks(folder, now):
    """Today's blocks from the newest plan file for today; [] if there is none."""
    day = now.strftime("%Y-%m-%d")
    try:
        names = sorted((n for n in os.listdir(folder) if (m := _NAME.match(n)) and m[1] == day),
                       reverse=True)
    except OSError:
        return []
    if not names:
        return []
    path = os.path.join(folder, names[0])
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return []
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        blocks = data["blocks"][:MAX_BLOCKS]
    except (OSError, ValueError, KeyError, TypeError):
        # A half-synced file reads properly on a later tick.
        logger.warning("could not read plan %s", names[0])
        return []
    return [b for b in (_parse_block(raw, day) for raw in blocks) if b]


def _load_started():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_started(started):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(started, f)
    os.replace(tmp, STATE_PATH)


def tick(now=None, sessions=None, settings=None, notify=None, popup=None):
    """Warns ahead of a block and starts it. Returns its title if it started one."""
    now = now or datetime.now()
    folder = plan_folder()
    if not folder:
        return None
    if sessions is None:
        import session_manager as sessions
    day = now.strftime("%Y-%m-%d")
    done = _load_started().get(day, [])
    for block in load_blocks(folder, now):
        key = f"{block['id']}@{block['start']:%H:%M}"
        if key in done or now >= block["end"]:
            continue
        ahead = (block["start"] - now).total_seconds()
        if ahead > 0:
            due = [w for w, _ in WARNINGS if ahead <= w]
            if due and notify:
                warned = _warned.setdefault(key, set())
                if min(due) not in warned:
                    warned.update(due)   # opened late: only the nearest warning, not all of them
                    notify(f"{block['title']} in {dict(WARNINGS)[min(due)]}", "Wrap up what you're doing.")
            continue
        status = sessions.get_status()
        if status["isActive"] and not status.get("isPaused"):
            return None          # whatever is running wins; a paused one is set aside by start_session
        if settings is None:
            import config
            settings = config.load_config()
        allowed_apps = {a.lower() for a in block["apps"]}
        sessions.start_session(
            (block["end"] - now).total_seconds() / 60,
            "hard",
            [p for p in settings.get("processBlocklist", []) if str(p).lower() not in allowed_apps],
            list(settings.get("domainWhitelist", [])) + block["sites"],
            source="plan",
            event_title=block["title"],
        )
        _mark_done(day, key)
        if popup:
            popup(block["title"], f"{block['todo'] or block['title']}\n\nUntil {block['end']:%H:%M}.")
        return block["title"]
    return None


def _mark_done(day, key):
    # Only today's entry is kept: older ones can never be due again.
    _save_started({day: _load_started().get(day, []) + [key]})


def write_summary(now=None, history=None):
    """Puts today's focus sessions in the plan folder as "CARMEN YYYY-MM-DD.md", so
    whoever writes the plan can see what happened. Titles, times and violation counts
    only: never the sites or apps. Returns True if the file changed."""
    now = now or datetime.now()
    folder = plan_folder()
    if not folder:
        return False
    if history is None:
        import session_history
        history = session_history.load_all()
    day = now.strftime("%Y-%m-%d")
    lines = []
    for entry in history:
        start, end = str(entry.get("startTime", "")), str(entry.get("endTime", ""))
        if not start.startswith(day):
            continue
        title = entry.get("eventTitle") or "Focus session"
        lines.append(f"- {start[11:16]}-{end[11:16]} {title}: ended {entry.get('endType') or '?'}, "
                     f"{int(entry.get('violationCount') or 0)} slips")
    if not lines:
        return False
    text = f"# CARMEN {day}\n\n" + "\n".join(sorted(lines)) + "\n"
    path = os.path.join(folder, f"CARMEN {day}.md")
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == text:
                return False
    except (OSError, UnicodeError):
        pass
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return True


def _toast(title, body):
    import calendar_toast
    calendar_toast.show_toast(title, body)


def _popup(title, body):
    import qt_gui_thread

    def show():
        from qt_ui import plan_start_popup
        plan_start_popup.show_popup(title, body)

    qt_gui_thread.run_on_gui_thread(show)


def start(stop_event):
    import threading

    def run():
        ticks = 0
        while not stop_event.is_set():
            try:
                tick(notify=_toast, popup=_popup)
                if ticks % SUMMARY_SECONDS == 0:
                    write_summary()
                    if plan_folder():
                        import plan_brain
                        plan_brain.export_board(plan_folder())
            except Exception:
                logger.exception("plan inbox failed")
            ticks += 1
            stop_event.wait(POLL_SECONDS)

    threading.Thread(target=run, daemon=True).start()
