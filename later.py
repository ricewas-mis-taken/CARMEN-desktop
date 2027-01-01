"""What Claude said it would do at a certain time, so that it isn't just talk. Kept on this computer, done when the time comes."""
import json
import logging
import os
import threading
from datetime import datetime, timedelta

import paths

STATE_PATH = paths.private_path("later.json")
LATE_HOURS = 6                   # the computer was off: after this it is only said, not done
logger = logging.getLogger(__name__)
_lock = threading.RLock()


def _load():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return [d for d in data if isinstance(d, dict) and d.get("at") and d.get("what")]
    except (OSError, ValueError):
        return []


def _save(data):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


def add(at, what, now=None):
    """`at`: "19:28", today or else tomorrow, or "2027-01-02T09:00"."""
    now = now or datetime.now()
    if "T" in at:
        when = datetime.fromisoformat(at)
    else:
        when = datetime.combine(now.date(), datetime.strptime(at, "%H:%M").time())
        if when < now - timedelta(minutes=1):
            when += timedelta(days=1)
    with _lock:
        _save((_load() + [{"at": when.isoformat(), "what": " ".join(str(what).split())[:400]}])[-50:])
    return when


def waiting():
    return sorted(_load(), key=lambda d: d["at"])


def tick(do, say, now=None):
    """Does what is due. `do(text)` returns what to tell him."""
    now = now or datetime.now()
    with _lock:
        data = _load()
        due = [d for d in data if datetime.fromisoformat(d["at"]) <= now]
        if not due:
            return 0
        _save([d for d in data if d not in due])
    for d in due:
        late = now - datetime.fromisoformat(d["at"])
        if late > timedelta(hours=LATE_HOURS):
            say(f"I was going to do this earlier, but the computer was off: {d['what']}")
            continue
        try:
            said = do(f"(It is time for something you told Lucas you would do: {d['what']}. Do it now and tell him in one sentence.)")
        except Exception:
            logger.exception("later failed")
            said = None
        say(said or f"It's time: {d['what']}")
    return len(due)
