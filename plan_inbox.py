"""Starts focus sessions from a study plan another tool drops in a folder.

The folder (normally a Google Drive folder synced to this computer) holds files
named plan-YYYY-MM-DD-HHMM.json; the newest name for today wins:

    {"date": "2027-01-04",
     "blocks": [{"id": "calc", "title": "Calc", "start": "16:30", "end": "17:20"}]}

Off until private/plan_folder.txt names the folder. A plan only says when to
focus and on what: what gets blocked is always the saved lists on this computer.
It never replaces a session that is already running, and a block that was started
once is not started again, so ending it early stays ended.
"""
import json
import logging
import os
import re
from datetime import datetime

import paths

FOLDER_FILE = paths.private_path("plan_folder.txt")
STATE_PATH = paths.private_path("plan_inbox_state.json")
POLL_SECONDS = 20
MAX_BLOCK_MINUTES = 180
MAX_BLOCKS = 12
MAX_FILE_BYTES = 64 * 1024
_NAME = re.compile(r"^plan-(\d{4}-\d{2}-\d{2})-(\d{4})\.json$")

logger = logging.getLogger(__name__)


def plan_folder():
    try:
        with open(FOLDER_FILE, encoding="utf-8-sig") as f:
            folder = f.read().strip().strip('"')
    except (OSError, UnicodeError):
        return None
    return folder if folder and os.path.isdir(folder) else None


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
            "title": title, "start": start, "end": end}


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


def tick(now=None, sessions=None, settings=None, notify=None):
    """Starts the block that covers `now`, if any. Returns its title, else None."""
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
        if key in done or not block["start"] <= now < block["end"]:
            continue
        if sessions.get_status()["isActive"]:
            return None          # whatever is running (or paused) wins
        if settings is None:
            import config
            settings = config.load_config()
        sessions.start_session(
            (block["end"] - now).total_seconds() / 60,
            "soft",          # nobody is there to agree to a hard lock when a plan starts one
            list(settings.get("processBlocklist", [])),
            list(settings.get("domainWhitelist", [])),
            source="plan",
            event_title=block["title"],
        )
        # Only today's entry is kept: older ones can never be due again.
        _save_started({day: done + [key]})
        if notify:
            notify("Study block", f"{block['title']} until {block['end']:%H:%M}.")
        return block["title"]
    return None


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


def start(stop_event):
    import threading

    def run():
        while not stop_event.is_set():
            try:
                tick(notify=_toast)
                write_summary()
            except Exception:
                logger.exception("plan inbox failed")
            stop_event.wait(POLL_SECONDS)

    threading.Thread(target=run, daemon=True).start()
