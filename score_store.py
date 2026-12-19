"""Carmen Score: one number from 0 to 1000 that is never reset.

It starts at 500 and every day it is settled it goes up or down. The score is the sum of a ledger of events,
so it is permanent: nothing restarts it at the end of a week or a month.

Every event has a key made from what it is about (goal:<date>, period:<task>:<start>, review:<id>, ...), and
an event whose key is already in the ledger is ignored. Settling twice, or catching up after the app was
closed for days, can therefore never count a day twice. Settling only looks at days after the ledger began.

What earns and costs points (all small: a good day is about +12, a bad one about -18):
  - the day's per-day goals: from +12 when all met, down to -18 when none of it was done
  - time beyond the day's goals: up to +8 more (half again as much as asked earns the full +8)
  - a week / month / custom goal: only at the END of its period, +20 if met, down to -30 if untouched
  - a review done on or before its due date: +6; later than that costs 3 more per day (to -15)
  - a review left overdue: -3 for each day, for at most 10 days per due date
  - things set aside (out of rotation) never cost anything
  - the nightly plan (plan_store): +4 for making one, then -7 to +7 for how much of it was done
Pauses and unblocks add their own events through add_event()."""
import json
import os
import threading
import breaks
from datetime import date, datetime, timedelta

import paths

PATH = paths.private_path("score.json")

BASE = 500
MIN_SCORE = 0
MAX_SCORE = 1000
MAX_CATCH_UP_DAYS = 60
OVERDUE_DAY_COST = 3
OVERDUE_MAX_DAYS = 10
OVER_BONUS_MAX = 8            # most a day can earn for time beyond its goals
PERIOD_OVER_BONUS_MAX = 10
OVER_FULL_BONUS_AT = 0.5      # going 50% past the goal earns the most

_lock = threading.RLock()


def _empty():
    return {"version": 1, "events": [], "settledThrough": None}


def clean_events(items):
    """Only well-formed events. Another computer may send its whole ledger as one record (an item holding an
    "events" list): its events are unpacked into this one's list instead of being kept as a broken event."""
    flat = []
    for item in items or []:
        if isinstance(item, dict) and isinstance(item.get("events"), list):
            flat.extend(item["events"])
        else:
            flat.append(item)
    seen, good = set(), []
    for event in flat:
        if (isinstance(event, dict) and isinstance(event.get("key"), str) and isinstance(event.get("date"), str)
                and isinstance(event.get("points"), (int, float)) and event["key"] not in seen):
            seen.add(event["key"])
            good.append(event)
    return good


def load():
    try:
        with open(PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("events"), list):
            data.setdefault("settledThrough", None)
            data["events"] = clean_events(data["events"])
            return data
    except (OSError, ValueError):
        pass
    return _empty()


def _save(data):
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, PATH)


def _live(events):
    """The events that count: well-formed and not deleted. Anything else (a tombstone, or a stray record
    that sync pulled in by mistake) is ignored instead of crashing every page that shows the score."""
    return [e for e in events
            if isinstance(e, dict) and not e.get("isDeleted") and isinstance(e.get("key"), str)
            and isinstance(e.get("date"), str) and isinstance(e.get("points"), (int, float))]


def clamp(value):
    return max(MIN_SCORE, min(MAX_SCORE, value))


def score(data=None):
    """The score now. The running total is clamped after every event, so a long bad stretch bottoms out at
    0 and the first good day after it climbs from 0, not from a hidden negative."""
    data = data or load()
    total = BASE
    for event in sorted(_live(data["events"]), key=lambda e: (e["date"], e["key"])):
        total = clamp(total + event["points"])
    return total


def score_through(day, data=None):
    """What the score was at the end of `day`."""
    data = data or load()
    cut = day.isoformat()
    total = BASE
    for event in sorted(_live(data["events"]), key=lambda e: (e["date"], e["key"])):
        if event["date"] <= cut:
            total = clamp(total + event["points"])
    return total


def grade(value):
    return "A" if value >= 800 else "B" if value >= 650 else "C" if value >= 500 else "D" if value >= 350 else "F"


def add_event(key, day, kind, points, note="", _data=None):
    """Adds one event unless its key is already there. Returns True when it was added."""
    points = int(points)
    own = _data is None
    with _lock:
        data = _data if _data is not None else load()
        if any(e["key"] == key for e in data["events"]):
            return False
        data["events"].append({"key": key, "date": day.isoformat() if hasattr(day, "isoformat") else str(day),
                               "kind": kind, "points": points, "note": note,
                               "updatedAt": datetime.now().isoformat()})
        if own:
            _save(data)
        return True


def events(include_deleted=True):
    """The ledger's events, for sync (it treats them like any other keyed record)."""
    with _lock:
        return load()["events"]


def save_events(items):
    """Writes events merged in from another computer, keeping this one's own settled-through day."""
    with _lock:
        data = load()
        data["events"] = clean_events(items)
        _save(data)


def stamp_unsynced():
    """Events from before the ledger synced have no stamp; give them one (once) so the next sync sends them."""
    with _lock:
        data = load()
        changed = False
        for event in data["events"]:
            if not event.get("updatedAt"):
                event["updatedAt"] = datetime.now().isoformat()
                changed = True
        if changed:
            _save(data)


def events_between(first, last, data=None):
    data = data or load()
    a, b = first.isoformat(), last.isoformat()
    return [e for e in _live(data["events"]) if a <= e["date"] <= b]


def record_review(session_key, due_iso, done_day, name=""):
    """Scores one finished review against the day it was due."""
    try:
        due = date.fromisoformat(str(due_iso)[:10])
    except ValueError:
        return False
    late = max(0, (done_day - due).days)
    points = 6 - min(late * 3, 21) if late else 6
    note = f"{name}: on time" if not late else f"{name}: {late} day{'s' if late != 1 else ''} late"
    return add_event(f"review:{session_key}", done_day, "review", points, note.strip(": "))


def settle(today=None, tasks=None, sessions=None, overdue=None):
    """Settles every day after the last settled one, up to yesterday. `overdue(day)` returns the
    [(problem id, due date)] that were overdue on that day and not set aside. Returns the points added."""
    import tasks_store
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    with _lock:
        data = load()
        began = data["settledThrough"]
        if began is None:
            data["settledThrough"] = yesterday.isoformat()      # nothing is judged before the score began
            _save(data)
            return 0
        start = date.fromisoformat(began) + timedelta(days=1)
        start = max(start, yesterday - timedelta(days=MAX_CATCH_UP_DAYS - 1))
        if start > yesterday:
            return 0
    tasks = tasks if tasks is not None else tasks_store.load_tasks()
    if sessions is None:
        import session_history
        sessions = session_history.load_all()
    added = 0
    with _lock:
        data = load()
        day = start
        while day <= yesterday:
            added += _settle_day(data, day, tasks, sessions, overdue, tasks_store)
            day += timedelta(days=1)
        data["settledThrough"] = yesterday.isoformat()
        _save(data)
    return added


def backfill(today=None, days=90, tasks=None, sessions=None):
    """Scores the days before the score began, from the history that exists: each day's goals and each
    week / month goal that ended. Reviews, overdue time and pauses are left out because what they
    were judged against (due dates, pause reasons) was never recorded. Days already scored are skipped, so
    running it again changes nothing. Returns the number of events added."""
    import tasks_store
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    tasks = tasks if tasks is not None else tasks_store.load_tasks()
    if sessions is None:
        import session_history
        sessions = session_history.load_all()
    starts = [str(e.get("startTime"))[:10] for e in sessions if e.get("startTime")]
    if not starts:
        return 0
    first = max(date.fromisoformat(min(starts)), yesterday - timedelta(days=days - 1))
    added = 0
    with _lock:
        data = load()
        day = first
        while day <= yesterday:
            added += _settle_day(data, day, tasks, sessions, None, tasks_store)
            day += timedelta(days=1)
        if data["settledThrough"] is None:
            data["settledThrough"] = yesterday.isoformat()
        _save(data)
    return added


def _settle_day(data, day, tasks, sessions, overdue, tasks_store):
    before = len(data["events"])
    if breaks.on_break(day):
        return 0                          # a day off is neither earned nor lost
    required = logged = extra = 0.0
    for task in tasks:
        if _created_after(task, day):
            continue                      # the goal did not exist yet
        if tasks_store.is_period_task(task):
            _, end = tasks_store.period_bounds(task, day)
            if end == day:
                _settle_period(data, task, day, sessions, tasks_store)
            continue
        snap = tasks_store.goal_snapshot(task, day, sessions)
        if snap["required"] > 0:
            required += snap["required"]
            logged += min(snap["logged"], snap["required"])
            extra += max(0.0, snap["logged"] - snap["required"])
    if required > 0:
        ratio = logged / required
        add_event(f"goal:{day.isoformat()}", day, "goals", round((ratio - 0.6) * 30),
                  f"{round(ratio * 100)}% of the day's goals", _data=data)
        bonus = round(min(1.0, extra / required / OVER_FULL_BONUS_AT) * OVER_BONUS_MAX)
        if bonus > 0:
            add_event(f"extra:{day.isoformat()}", day, "extra", bonus,
                      f"{round(extra)} min beyond the day's goals", _data=data)
    if overdue is not None:
        for problem_id, due in overdue(day):
            days = (day - due).days
            if 1 <= days <= OVERDUE_MAX_DAYS:
                add_event(f"overdue:{problem_id}:{due.isoformat()}:{day.isoformat()}", day, "overdue",
                          -OVERDUE_DAY_COST, f"review {days} day{'s' if days != 1 else ''} overdue", _data=data)
    import plan_store
    plan_store.score_day(day, data)               # the nightly plan: +4 for making one, up to +/-7 for how it went
    return len(data["events"]) - before


def _created_after(task, day):
    try:
        return date.fromisoformat(str(task.get("createdAt") or "")[:10]) > day
    except ValueError:
        return False


def _settle_period(data, task, day, sessions, tasks_store):
    start, _ = tasks_store.period_bounds(task, day)
    required = tasks_store.required_minutes_for_period(task, day)
    if required <= 0:
        return
    logged = tasks_store.logged_seconds_for_period(task, day, sessions) / 60
    ratio = min(1.0, logged / required)
    points = 20 if ratio >= 1.0 else -round(30 * (1 - ratio))
    if logged > required:
        more = round(min(1.0, (logged / required - 1) / OVER_FULL_BONUS_AT) * PERIOD_OVER_BONUS_MAX)
        if more > 0:
            add_event(f"periodextra:{task.get('id')}:{start.isoformat()}", day, "extra", more,
                      f"{task.get('name', 'Goal')}: beyond its {tasks_store.period_phrase(task)} goal", _data=data)
    add_event(f"period:{task.get('id')}:{start.isoformat()}", day, "period", points,
              f"{task.get('name', 'Goal')}: {round(ratio * 100)}% of its {tasks_store.period_phrase(task)} goal",
              _data=data)


def settle_now():
    """Settles up to yesterday with the live data. Safe to call often: it does nothing when up to date."""
    import review_store
    breaks.apply_due()                    # a booked break starting today moves its reviews first
    return settle(overdue=review_store.overdue_on)


def start(stop_event, every_seconds=3600):
    """Settles at start-up and again every hour, so a day that ends while Carmen is open is settled
    without a restart."""
    def run():
        while not stop_event.is_set():
            try:
                settle_now()
            except Exception:
                import logging
                logging.getLogger(__name__).exception("score settle failed")
            stop_event.wait(every_seconds)
    thread = threading.Thread(target=run, daemon=True, name="score-settle")
    thread.start()
    return thread
