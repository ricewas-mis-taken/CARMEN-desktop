"""Nothing said in a lesson or a chat is lost, whether he walks off, closes the window, or the computer restarts.

Two safeguards that don't need each other. Carmen itself writes every message into the brain the moment it is said, so
that much never depends on Claude. And each lesson is on a list until its note is finished: one that was cut off is
opened again if its block is still on, or finished quietly in the background if it is not."""
import glob
import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta

import paths

STATE_PATH = paths.private_path("lessons_unfinished.json")
RETRY_SECONDS = 300
MAX_TRIES = 6
FORGET_AFTER = timedelta(days=2)
WRAP_UP = "Time is up. Do not ask me anything else: save the lesson note now with its 'Another session' line."
LEFT = ("I left without finishing. Do not ask me anything. Save the lesson note now from what we did: covered, what I got "
        "wrong, the exact question we stopped at, what is left, and its 'Another session' line.")

logger = logging.getLogger(__name__)
_lock = threading.RLock()
_live = set()          # sessions with a window open or being finished right now
_DONE = re.compile(r"^\W*another session\W*(yes|no)", re.I | re.M)


def _load():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, STATE_PATH)


def write_down(folder, kind, title, who, text, now=None):
    """Adds a message to the day's transcript in the brain. Never raises: a full disk must not stop a lesson."""
    now = now or datetime.now()
    path = os.path.join(folder, f"{kind} {now:%Y-%m-%d}.md")
    try:
        with _lock:
            new = not os.path.exists(path)
            with open(path, "a", encoding="utf-8") as f:
                if new:
                    f.write(f"# {kind} {now:%Y-%m-%d}\n\nWord for word, written by Carmen as it was said.\n")
                f.write(f"\n**{now:%H:%M} {who}** ({' '.join(title.split())[:80]})\n\n{text.strip()}\n")
    except OSError:
        logger.warning("could not write the %s", kind)


# --- lessons that are not finished yet ---

def begin(session, folder, topic, until, now=None):
    now = now or datetime.now()
    with _lock:
        _live.add(session)
        data = _load()
        data[session] = {"folder": folder, "topic": topic, "until": until.isoformat() if until else None,
                         "began": now.isoformat(), "started": False, "talk": [], "tries": 0}
        _save(data)


def heard(session, who, text):
    """A message was said. The last few are kept so the window can show them again."""
    with _lock:
        data = _load()
        if session in data:
            entry = data[session]
            entry["talk"] = (entry["talk"] + [[who, text]])[-12:]
            entry["started"] = entry["started"] or who == "claude"
            _save(data)
            write_down(entry["folder"], "Transcript", entry["topic"], "Claude" if who == "claude" else "Lucas", text)


def take_back(topic):
    """(session, entry) of a lesson on `topic` he closed, to open again, or None."""
    with _lock:
        data = _load()
        for session, entry in data.items():
            if entry["topic"] == topic and entry["started"] and session not in _live:
                entry["closed"] = False
                _save(data)
                _live.add(session)
                return session, entry
    return None


def note_done(folder, began):
    """True once a lesson note written since `began` has its last line."""
    for path in glob.glob(os.path.join(glob.escape(folder), "Lesson *.md")):
        try:
            if os.path.getmtime(path) >= began.timestamp() - 1:
                with open(path, encoding="utf-8") as f:
                    if _DONE.search(f.read(100_000).replace("\\", "")):
                        return True
        except (OSError, UnicodeError):
            continue
    return False


def finished(session):
    """True if this lesson's note is complete (and forgets the lesson)."""
    with _lock:
        data = _load()
        entry = data.get(session)
        if entry is None:
            return True
        if not note_done(entry["folder"], datetime.fromisoformat(entry["began"])):
            return False
        del data[session]
        _save(data)
        return True


def let_go(session, closed):
    """The window is gone. sweep() takes it from here."""
    with _lock:
        _live.discard(session)
        data = _load()
        if session in data and closed:
            data[session]["closed"] = True
            _save(data)


def sweep(ask_fn, reopen, now=None, background=True):
    """Looks after lessons that have no window: opens one again if Carmen restarted during its block, and gets the
    note of any other one finished."""
    now = now or datetime.now()
    with _lock:
        waiting = {s: e for s, e in _load().items() if s not in _live}
    for session, entry in waiting.items():
        until = datetime.fromisoformat(entry["until"]) if entry.get("until") else None
        too_old = now - datetime.fromisoformat(entry["began"]) > FORGET_AFTER
        if finished(session):
            continue
        if not entry["started"] or too_old or entry["tries"] >= MAX_TRIES:
            _drop(session)                       # nothing was said, or Claude can't: the transcript has it all
            continue
        if not entry.get("closed") and until and until > now + timedelta(minutes=2):
            _live.add(session)
            reopen(session, entry)
            continue
        if entry.get("tried") and (now - datetime.fromisoformat(entry["tried"])).total_seconds() < RETRY_SECONDS:
            continue
        _live.add(session)
        with _lock:
            data = _load()
            data[session].update(tries=entry["tries"] + 1, tried=now.isoformat())
            _save(data)

        def work(session=session, entry=entry):
            try:
                ask_fn(entry["folder"], f"(Now {now:%Y-%m-%d %H:%M})\n{LEFT}", session, False)
                finished(session)
            except Exception:
                logger.exception("could not finish a lesson note")
            finally:
                _live.discard(session)

        if background:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()


def _drop(session):
    with _lock:
        data = _load()
        data.pop(session, None)
        _save(data)
