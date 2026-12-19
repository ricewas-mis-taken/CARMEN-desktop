"""On break: days that freeze the streak, goals, score and review schedule.

A break is {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"} (both included), kept in config["breaks"] -- a shared
setting, so every computer agrees. Past breaks stay: the streak is rebuilt from history every time, so a
forgotten break would break it after the fact.

Review due dates are moved once, by start() / end_now(), on the computer where the button was pressed. Review
rows already sync, so nothing may ever shift them just because it *noticed* a break."""
import os
from datetime import date, timedelta

import config

MAX_DAYS = 60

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


def start(last_day, today=None):
    """Goes on break from today through `last_day`. Returns how many reviews were pushed back, or None if it
    can't (already on a break, or the day is in the past or too far off)."""
    import review_store
    today = today or date.today()
    days = (last_day - today).days + 1
    if active(today) or not 1 <= days <= MAX_DAYS:
        return None
    moved = review_store.shift_due_dates(days)
    entry = {"start": today.isoformat(), "end": last_day.isoformat()}
    config.update_config(lambda cfg: cfg.update(breaks=list(cfg.get("breaks") or []) + [entry]))
    return moved


def end_now(today=None):
    """Ends the running break: today counts as a normal day again, and reviews come back by the days left
    (ones reviewed during the break keep the date that review gave them)."""
    import review_store
    today = today or date.today()
    running = active(today)
    if running is None:
        return False
    first, last = running
    review_store.shift_due_dates(-((last - today).days + 1), untouched_since=first)
    old = {"start": first.isoformat(), "end": last.isoformat()}

    def change(cfg):
        kept = [b for b in (cfg.get("breaks") or []) if b != old]
        if first < today:
            kept.append({"start": old["start"], "end": (today - timedelta(days=1)).isoformat()})
        cfg["breaks"] = kept

    config.update_config(change)
    return True
