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
from datetime import datetime, timedelta

import paths

FOLDER_FILE = paths.private_path("plan_folder.txt")
STATE_PATH = paths.private_path("plan_inbox_state.json")
POLL_SECONDS = 5
WARN_SECONDS = 5 * 60
ANSWER_SECONDS = 2 * 60
SNOOZE_SECONDS = 10 * 60
MAX_SNOOZES = 2
AWAY_SECONDS = 10 * 60
MAX_BLOCK_MINUTES = 180
MAX_BLOCKS = 12
MAX_FILE_BYTES = 64 * 1024
_NAME = re.compile(r"^plan-(\d{4}-\d{2}-\d{2})-(\d{4})\.json$")

logger = logging.getLogger(__name__)
_pending = {}   # per block: warned, asked, answer, snoozes. A restart just asks again.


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


def answer(key, choice):
    """"start", "snooze" or "skip", from the prompt window."""
    _pending.setdefault(key, {})["answer"] = choice


def tick(now=None, sessions=None, settings=None, notify=None, ask=None, dismiss=None,
         idle_seconds=0):
    """Warns, asks, then starts the block that covers `now`. Returns its title if it
    started one, else None. Nothing starts while he is away from the computer."""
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
        state = _pending.setdefault(key, {})
        if now < block["start"]:
            if (block["start"] - now).total_seconds() <= WARN_SECONDS and not state.get("warned"):
                state["warned"] = True
                if notify:
                    notify("Coming up", f"{block['title']} at {block['start']:%H:%M}. Wrap up what you're doing.")
            continue
        choice = state.pop("answer", None)
        if choice == "skip":
            _mark_done(day, key, f"- {block['start']:%H:%M} {block['title']}: skipped")
            return None
        if choice == "snooze":
            state["snoozes"] = state.get("snoozes", 0) + 1
            state["until"] = now + timedelta(seconds=SNOOZE_SECONDS)
            state.pop("asked", None)
            return None
        busy = sessions.get_status()["isActive"]   # whatever is running (or paused) wins
        away = idle_seconds >= AWAY_SECONDS
        if choice != "start" and (busy or away):
            if state.pop("asked", None) and dismiss:
                dismiss()
            return None
        if busy:
            return None
        if choice != "start":
            if now < state.get("until", now):
                return None
            if ask:
                if "asked" not in state:
                    state["asked"] = now
                    ask(key, block["title"], state.get("snoozes", 0) < MAX_SNOOZES)
                    return None
                if (now - state["asked"]).total_seconds() < ANSWER_SECONDS:
                    return None
        if dismiss:
            dismiss()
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
        _mark_done(day, key)
        if notify:
            notify("Study block", f"{block['title']} until {block['end']:%H:%M}.")
        return block["title"]
    return None


def _mark_done(day, key, note=None):
    # Only today's entries are kept: older ones can never be due again.
    old = _load_started()
    data = {day: old.get(day, []) + [key]}
    notes = old.get("notes", {}).get(day, []) + ([note] if note else [])
    if notes:
        data["notes"] = {day: notes}
    _save_started(data)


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
    lines += _load_started().get("notes", {}).get(day, [])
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


def _ask(key, title, can_snooze):
    import qt_gui_thread

    def show():
        from qt_ui import plan_start_dialog
        plan_start_dialog.open_prompt(title, ANSWER_SECONDS, can_snooze,
                                      lambda choice: answer(key, choice))

    qt_gui_thread.run_on_gui_thread(show)


def _dismiss():
    import qt_gui_thread

    def close():
        from qt_ui import plan_start_dialog
        plan_start_dialog.close_prompt()

    qt_gui_thread.run_on_gui_thread(close)


def start(stop_event):
    import threading

    import activity

    def run():
        while not stop_event.is_set():
            try:
                tick(notify=_toast, ask=_ask, dismiss=_dismiss, idle_seconds=activity.idle_seconds())
                write_summary()
            except Exception:
                logger.exception("plan inbox failed")
            stop_event.wait(POLL_SECONDS)

    threading.Thread(target=run, daemon=True).start()
