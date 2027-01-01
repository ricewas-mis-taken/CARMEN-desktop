"""Starts focus sessions from a study plan in a synced folder.

The folder (normally a Google Drive folder) holds files named plan-YYYY-MM-DD-HHMM.json;
the newest name for today wins:

    {"date": "2027-01-04",
     "blocks": [{"id": "calc", "title": "Calc", "todo": "Bonus 11", "start": "16:30",
                 "end": "17:20", "sites": ["desmos.com"], "apps": ["code.exe"]}]}

Off until private/plan_folder.txt names the folder. Warns 5 min, 1 min, 30 s and 15 s
ahead, then starts a hard lock with the saved lists, plus whatever that block allows.
It never replaces a session that is already running, and a block starts only once.

When a block is due it first asks "ready?": Start now, 5 more minutes (twice), or
Something came up (30 minutes, with a reason the planner gets to read). No answer in
3 minutes and it starts anyway. Holding a block never moves its end.
"""
import glob
import json
import sys
import logging
import os
import re
import threading
from datetime import datetime, timedelta

import paths

FOLDER_FILE = paths.private_path("plan_folder.txt")
STATE_PATH = paths.private_path("plan_inbox_state.json")
POLL_SECONDS = 1
SUMMARY_SECONDS = 30
WARNINGS = ((300, "5 minutes"), (60, "1 minute"), (30, "30 seconds"), (15, "15 seconds"))
ANSWER_SECONDS = 180
SNOOZE_MINUTES = 5
MAX_SNOOZES = 2
LATER_MINUTES = 30
MOVED = "block moved"
SHORT_PUSH = 15                # minutes a paused block can be pushed back and stay the same session
RAN_OVER = "not finished: something else ran in its place"
MAX_BLOCK_MINUTES = 180
MAX_BLOCKS = 40
MAX_FILE_BYTES = 64 * 1024
_REST = re.compile(r"^\W*(break|food|free time|lunch|dinner|breakfast|appointment)\b", re.I)
_NAME = re.compile(r"^plan-(\d{4}-\d{2}-\d{2})-(\d{4})\.json$")

logger = logging.getLogger(__name__)
CHANGING = threading.RLock()     # held while a plan and the running session are changed together
_warned = {}   # per block: which warnings have gone out
_asked = {}    # per block: when "ready?" was put up
_go = set()    # blocks he said Start to


def talk_folder():
    """The brain folder for talking and asking. A Mac that was never told where it is looks on Google Drive, so the voice
    works there at once. Only plan_folder() starts blocks and coaches: one computer does that."""
    folder = plan_folder()
    if folder or sys.platform != "darwin":
        return folder
    found = glob.glob(os.path.expanduser("~/Library/CloudStorage/GoogleDrive-*/My Drive/*/CARMEN board.md"))
    return os.path.dirname(max(found, key=os.path.getmtime)) if found else None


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


def is_rest(block):
    """Meals and breaks are on the plan to be seen, never to lock the computer."""
    return bool(_REST.match(block["title"]))


# (name, earliest, latest) in minutes: a day that works right through one of these gets the meal put in
_MEALS = (("Food: lunch", 12 * 60, 15 * 60), ("Food: dinner", 17 * 60 + 30, 20 * 60))
MEAL_MINUTES = 45


def with_meals(blocks):
    """`blocks` with lunch and dinner in it, whoever wrote the plan. A meal goes at the first break between
    blocks once it is time to eat, and what follows moves back until a gap takes it up."""
    for title, first, latest in _MEALS:
        blocks = sorted(blocks, key=lambda b: b["start"])
        work = [b for b in blocks if not is_rest(b)]
        if not work:
            return blocks
        midnight = work[0]["start"].replace(hour=0, minute=0, second=0, microsecond=0)
        opens, closes = midnight + timedelta(minutes=first), midnight + timedelta(minutes=latest)
        if work[0]["start"] >= closes or work[-1]["end"] <= opens or work[0]["start"] >= opens:
            continue                     # the day starts after it or is over before it
        if any(is_rest(b) and b["start"] < closes and b["end"] > opens for b in blocks):
            continue
        at = opens
        for b in work:
            if b["start"] < at < b["end"]:
                at = b["end"]
        meal = {"id": title.split()[-1], "title": title, "todo": "", "sites": [], "apps": [],
                "start": at, "end": at + timedelta(minutes=MEAL_MINUTES)}
        moved, free = [dict(b) for b in blocks], meal["end"]
        for b in moved:
            if b["start"] >= at and b["start"] < free:
                b["start"], b["end"] = free, free + (b["end"] - b["start"])
            if b["start"] >= at:
                free = max(free, b["end"])
        if max(b["end"] for b in moved) < midnight + timedelta(days=1):
            blocks = moved + [meal]
    return sorted(blocks, key=lambda b: b["start"])


def load_blocks(folder, now):
    """That day's blocks: the plan, with what he accepted from the schedule pages in it."""
    import schedule_inbox
    return schedule_inbox.apply(_planned_blocks(folder, now), now)


def _own_ids(blocks):
    """Claude sometimes gives two blocks the same id; starting or moving one must not be the other."""
    seen = set()
    for b in blocks:
        while b["id"] in seen:
            b["id"] += "b"
        seen.add(b["id"])
    return blocks


def _planned_blocks(folder, now):
    """The blocks of the newest plan file for that day; [] if there is none."""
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
    return with_meals(_own_ids([b for b in (_parse_block(raw, day) for raw in blocks) if b]))


def _load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(day, done, holds):
    # Only today's entries are kept: older ones can never be due again.
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({day: done, "holds": {day: holds}}, f)
    os.replace(tmp, STATE_PATH)


def _day_state(day):
    data = _load_state()
    holds = data.get("holds")
    return list(data.get(day, [])), dict(holds.get(day, {})) if isinstance(holds, dict) else {}


def answer(key, choice, reason="", now=None):
    """What he pressed on "ready?": "start", "snooze" or "later"."""
    now = now or datetime.now()
    day = now.strftime("%Y-%m-%d")
    done, holds = _day_state(day)
    if choice == "start":
        _go.add(key)
        return
    hold = dict(holds.get(key, {}))
    if choice == "snooze":
        if hold.get("snoozes", 0) >= MAX_SNOOZES:
            return
        hold["snoozes"] = hold.get("snoozes", 0) + 1
        minutes = SNOOZE_MINUTES
    else:
        if hold.get("reason") or not reason.strip():
            return
        hold["reason"] = " ".join(reason.split())[:200]
        minutes = LATER_MINUTES
    hold["until"] = (now + timedelta(minutes=minutes)).isoformat()
    holds[key] = hold
    _asked.pop(key, None)
    _save_state(day, done, holds)


def current_task(title, now=None):
    """The to-do text of today's block with this title, for the mini timer."""
    now = now or datetime.now()
    folder = plan_folder()
    if not folder:
        return ""
    matches = [b for b in load_blocks(folder, now) if b["title"] == title]
    live = [b for b in matches if b["start"] <= now < b["end"]]
    return (live or matches)[0]["todo"] if matches else ""


def _drop_moved(sessions, blocks, now=None, folder=None):
    """The running block follows the plan. Moved, removed or renamed in it: it is over (left alone it would keep him
    locked, or keep coming back). Longer or shorter in it: so is the session."""
    status = sessions.get_status()
    if not (blocks and status.get("isActive") and status.get("source") == "plan" and status.get("endTime")):
        return
    end = datetime.fromisoformat(status["endTime"])
    same = [b for b in blocks if b["title"] == status.get("eventTitle")]
    if any(abs((b["end"] - end).total_seconds()) < 90 for b in same):
        return
    if status.get("isPaused") and not (now and any(b["start"] <= now < b["end"] for b in same)):
        # pushed back a few minutes so he can eat: it is still the same block, waiting for him
        soon = next((b for b in same if now and now < b["start"] <= now + timedelta(minutes=SHORT_PUSH)), None)
        if soon:
            sessions.set_end(soon["end"])
        else:
            sessions.end_session("manual", MOVED)
        return
    # running: only when the plan was written after it started, so a computer with an older copy leaves it alone
    if now is None or not folder or _newest(folder, now) < f"{datetime.fromisoformat(status['startTime']):%H%M}":
        return
    live = next((b for b in same if b["start"] <= now < b["end"]), None)
    if live:
        sessions.set_end(live["end"])
    else:
        sessions.end_session("manual", MOVED)


def _end_ran_over(sessions, now):
    """A block set aside for another session keeps its clock end. Past it, it is over, and the coach finds the rest a time."""
    for parked in sessions.get_status().get("parkedSessions") or []:
        if parked.get("source") == "plan" and parked.get("endTime") and datetime.fromisoformat(parked["endTime"]) <= now:
            sessions.end_parked_session(parked["parkId"], "manual", RAN_OVER)


def _newest(folder, now):
    """The time in the name of that day's newest plan, "" without one."""
    day = now.strftime("%Y-%m-%d")
    try:
        return max((m[2] for n in os.listdir(folder) if (m := _NAME.match(n)) and m[1] == day), default="")
    except OSError:
        return ""


_REST_OF = re.compile(r"^(?:(?:make-?up|finish|continue|redo|rest(?: of)?|the rest(?: of)?)\s*:?\s+)+(?=\S)", re.I)
_PART = re.compile(r"\s*(?:[,(:-]\s*)(?:the )?(?:rest|cont(?:inued|\.)?|part \d+|\d+ of \d+)\)?\s*$", re.I)


def plain_title(title):
    """The block's own name when this one is the rest of it: "Make-up: X", "Finish: X", "X (the rest)" are X."""
    text = str(title or "").strip()
    return _PART.sub("", _REST_OF.sub("", text)) or text


def _sites(always, block):
    """What a block may open. Claude so he can be taught, except in a mock contest, which has contest rules."""
    return _contest_rules(list(always) + block["sites"] + ["claude.ai"], block)


def _contest_rules(sites, block):
    if not re.search(r"\bmock\b", block["title"], re.I) or _is_after_mock(block["title"]):
        return list(sites)
    return [s for s in sites if not re.search(r"claude\.ai|usaco\.guide|chatgpt|openai|gemini|copilot", str(s), re.I)]


def _is_after_mock(title):
    return bool(re.search(r"upsolve|review|go over|fix", title, re.I))


def _task_of(block):
    """The daily task this block's time counts toward. Never a reason for a block not to start."""
    try:
        import plan_task
        return plan_task.for_block(block)
    except Exception:
        logger.exception("could not match a block to a task")
        return None


def _rules_of(task):
    try:
        import plan_task
        return plan_task.rules(task)
    except Exception:
        logger.exception("could not read a task's lists")
        return None


def tick(now=None, sessions=None, settings=None, notify=None, ask=None, started=None):
    """Warns ahead of a block, asks if he is ready, and starts it. Returns its title if it started one."""
    now = now or datetime.now()
    folder = plan_folder()
    if not folder:
        return None
    if sessions is None:
        import session_manager as sessions
    import breaks
    if breaks.on_break(now.date()):
        return None                      # a day off is off
    day = now.strftime("%Y-%m-%d")
    done, holds = _day_state(day)
    with CHANGING:
        blocks = load_blocks(folder, now)
        _drop_moved(sessions, blocks, now, folder)
        _end_ran_over(sessions, now)
    for block in blocks:
        key = f"{block['id']}@{block['start']:%H:%M}"
        if key in done or now >= block["end"] or is_rest(block):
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
        hold = holds.get(key, {})
        if hold.get("until", "") > now.isoformat():
            continue
        status = sessions.get_status()
        if status["isActive"] and not status.get("isPaused"):
            return None          # whatever is running wins; a paused one is set aside by start_session
        if ask and key not in _go:
            if key not in _asked:
                _asked[key] = now
                ask(key, block, MAX_SNOOZES - hold.get("snoozes", 0), not hold.get("reason"))
                return None
            if (now - _asked[key]).total_seconds() < ANSWER_SECONDS:
                return None
        if settings is None:
            import config
            settings = config.load_config()
        task, allowed_apps = _task_of(block), {a.lower() for a in block["apps"]}
        own = _rules_of(task)
        if own:                          # the lists he picked for that task, not what the planner thought of
            blocked, allowed = own["apps"], _contest_rules(own["sites"], block)
        else:
            blocked = [p for p in settings.get("processBlocklist", []) if str(p).lower() not in allowed_apps]
            allowed = _sites(settings.get("domainWhitelist", []), block)
        sessions.start_session(
            (block["end"] - now).total_seconds() / 60,
            "hard",
            blocked,
            allowed,
            source="plan",
            event_id=task,
            event_title=block["title"],
            **({"blocked_browser_profiles": own["profiles"]} if own and own["profiles"] else {}),
        )
        _asked.pop(key, None)
        _go.discard(key)
        _save_state(day, done + [key], holds)
        if started:
            started(block)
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
    for key, hold in _day_state(day)[1].items():
        if hold.get("reason"):
            lines.append(f"- {key.rsplit('@', 1)[1]} block put off, he said: {hold['reason']}")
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


def _on_gui(function):
    import qt_gui_thread
    qt_gui_thread.run_on_gui_thread(function)


def _ask(key, block, snoozes_left, can_put_off):
    def show():
        from qt_ui import plan_start_popup
        plan_start_popup.show_ready(block, snoozes_left, can_put_off,
                                    lambda choice, reason="": answer(key, choice, reason))

    _on_gui(show)


def _started(block=None):
    def show():
        from qt_ui import mini_timer, plan_start_popup
        plan_start_popup.close_popup()
        mini_timer.open_mini_timer()

    _on_gui(show)


def _open_lesson(topic, until):
    def show():
        from qt_ui import lesson_window
        lesson_window.open_lesson(plan_folder(), topic, until)

    _on_gui(show)


def _ask_lesson(*args):
    from qt_ui import lesson_window
    return lesson_window.ask(*args)


def _reopen_lesson(session, entry):
    def show():
        from qt_ui import lesson_window
        lesson_window.reopen(session, entry)

    _on_gui(show)


_reviews_planned = {"day": None}


def plan_reviews_once(now):
    """Once a day, reviews that are due or coming up and have no block get one."""
    if _reviews_planned["day"] == now.date() or not plan_folder():
        return
    _reviews_planned["day"] = now.date()
    try:
        import plan_brain
        for line in plan_brain.plan_reviews(plan_folder(), now):
            logger.info("%s", line)
    except Exception:
        logger.exception("could not plan the reviews")


def start(stop_event):
    import schedule_inbox
    schedule_inbox.start(stop_event, notify=_toast)

    def run():
        ticks = 0
        while not stop_event.is_set():
            try:
                tick(notify=_toast, ask=_ask, started=_started)
                plan_reviews_once(datetime.now())
                import block_end
                import session_manager
                block_end.start_review(session_manager)
                schedule_inbox.allow_calls(session_manager, datetime.now())
                if plan_folder():
                    import session_manager
                    import teach
                    now = datetime.now()
                    teach.open_for_running(session_manager.get_status(), load_blocks(plan_folder(), now), now,
                                           _open_lesson)
                if ticks % SUMMARY_SECONDS == 0:
                    if plan_folder():
                        import lesson_keeper
                        lesson_keeper.sweep(_ask_lesson, _reopen_lesson)
                        import teach
                        now = datetime.now()
                        teach.book_follow_ups(plan_folder(), now, load_blocks(plan_folder(), now), notify=_toast)
                    write_summary()
                    if plan_folder():
                        import plan_brain
                        plan_brain.export_board(plan_folder())
            except Exception:
                logger.exception("plan inbox failed")
            ticks += 1
            stop_event.wait(POLL_SECONDS)

    threading.Thread(target=run, daemon=True).start()
    import pause_judge
    pause_judge.start(stop_event)
