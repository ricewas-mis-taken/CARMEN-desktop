"""On break: days that freeze the streak, goals, score and review schedule.

A break is {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"} (both included), kept in config["breaks"] -- a shared
setting, so every computer agrees. Past breaks stay: the streak is rebuilt from history every time, so a
forgotten break would break it after the fact.

Review due dates are moved once, when a break begins, and only by the computer that made the break ("by"):
start() does it at once for a break from today, apply_due() on the first day of a scheduled one (or the next
time that computer is opened). Review rows already sync, so no other computer may shift them."""
import os
from datetime import date, timedelta

import config
import device_id

MAX_DAYS = 60
MAX_AHEAD_DAYS = 365

_cache = (None, [])


def _parse(raw):
    out = []
    for item in raw if isinstance(raw, list) else []:
        try:
            first, last = date.fromisoformat(item["start"]), date.fromisoformat(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if first <= last:
            out.append((first, last))
    return out


def all_breaks():
    """[(first, last)]. Cached on the config file's timestamp: goal maths asks once per day of history."""
    global _cache
    try:
        stat = os.stat(config.CONFIG_PATH)
        key = (config.CONFIG_PATH, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return []
    if _cache[0] != key:
        _cache = (key, _parse(config.load_config().get("breaks")))
    return _cache[1]


def on_break(day):
    return any(first <= day <= last for first, last in all_breaks())


def active(today=None):
    """(first, last) of the break running today, or None."""
    today = today or date.today()
    return next(((a, b) for a, b in all_breaks() if a <= today <= b), None)


def upcoming(today=None):
    """(first, last) of the next break that has not started yet, or None."""
    today = today or date.today()
    return next(iter(sorted((a, b) for a, b in all_breaks() if a > today)), None)


def _entries():
    return list(config.load_config().get("breaks") or [])


def _save(entries):
    config.update_config(lambda cfg: cfg.update(breaks=entries))


def apply_due(today=None):
    """Moves the reviews for any break of ours that has begun and not moved them yet. Returns how many moved."""
    import review_store
    today = today or date.today()
    entries, me, moved, changed = _entries(), device_id.get_device_id(), 0, False
    done = list(config.load_config().get("breaksShifted") or [])     # this computer's own memory of it
    for i, entry in enumerate(entries):
        span = _parse([entry])
        if not span or entry.get("shifted", True) or entry.get("by") != me:
            continue
        first, last = span[0]
        if first > today:
            continue
        if entry["start"] not in done:
            moved += review_store.shift_due_dates((last - first).days + 1, untouched_since=first)
            done.append(entry["start"])
        entries[i] = {**entry, "shifted": True}
        changed = True
    if changed:
        config.update_config(lambda cfg: cfg.update(breaks=entries, breaksShifted=done[-50:]))
    return moved


def start(last_day, first_day=None, today=None):
    """Books a break from `first_day` (today unless given) through `last_day`. Returns how many reviews moved
    now (0 for one booked ahead), or None if it can't be booked: one is already running or booked, or the
    dates are in the past, the wrong way round, too long or too far off."""
    today = today or date.today()
    first_day = first_day or today
    days = (last_day - first_day).days + 1
    if active(today) or upcoming(today) or first_day < today or not 1 <= days <= MAX_DAYS:
        return None
    if (first_day - today).days > MAX_AHEAD_DAYS:
        return None
    entry = {"start": first_day.isoformat(), "end": last_day.isoformat(),
             "by": device_id.get_device_id(), "shifted": False}
    config.update_config(lambda cfg: cfg.update(
        breaks=list(cfg.get("breaks") or []) + [entry],
        breaksShifted=[d for d in (cfg.get("breaksShifted") or []) if d != entry["start"]]))
    return apply_due(today)


def end_now(today=None):
    """Ends the running break, or cancels the booked one. Today counts as a normal day again, and reviews that
    had moved come back by the days left (ones reviewed during the break keep the date that review gave them)."""
    import review_store
    today = today or date.today()
    apply_due(today)                     # ours and not moved yet: move first, so there is something to undo
    span = active(today) or upcoming(today)
    if span is None:
        return False
    first, last = span
    entries = _entries()
    for i, entry in enumerate(entries):
        if _parse([entry]) == [span]:
            break
    else:
        return False
    if first <= today and entry.get("shifted", True):
        review_store.shift_due_dates(-((last - today).days + 1), untouched_since=first)
    if first < today:
        entries[i] = {**entry, "end": (today - timedelta(days=1)).isoformat()}   # unmoved stays so: its booker moves it
    else:
        del entries[i]
    _save(entries)
    return True
