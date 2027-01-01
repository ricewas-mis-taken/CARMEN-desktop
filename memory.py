"""What he tells Claude, kept for good. Remember.md in the brain holds it as one line per thing; every Claude in Carmen gets it.

He doesn't have to say "remember": a while after a talk, what he said is read once more and whatever will still matter later
is written down, and what changed is corrected. The talks themselves stay in the Coach and Chat notes, word for word."""
import logging
import os
import re
import threading
from datetime import date, datetime, timedelta

FILE = "Remember.md"
HEAD = "# Remember\n\nWhat Lucas told Claude. Newest last; he can edit this.\n\n"
QUIET_MINUTES = 3                # after the last thing he said
MANY = 12                        # or as soon as he said this much
SENT = 14000                     # characters of it that go along with a question
_SECRET = re.compile(r"\bpass(?:word|code)\b|\bpin\b.{0,12}\d|\b(?:\d[ -]?){13,19}\b|\b\d{3}-\d{2}-\d{4}\b|\b(?:sk|ghp|AIza)[-_A-Za-z0-9]{16,}", re.I)
logger = logging.getLogger(__name__)
_lock = threading.RLock()


def _path(folder):
    return os.path.join(folder, FILE)


def lines(folder):
    try:
        with open(_path(folder), encoding="utf-8") as f:
            return [x.rstrip("\n") for x in f if x.startswith("- ")]
    except OSError:
        return []


def brief(folder):
    """The newest of it that fits, or ""."""
    out, size = [], 0
    for line in reversed(lines(folder) if folder else []):
        size += len(line)
        if size > SENT:
            break
        out.append(line)
    return "\n".join(reversed(out))


def _plain(line):
    return " ".join(re.sub(r"^- (?:\d{4}-\d\d-\d\d: )?", "", line).lower().split()).strip(" .")


def _write(folder, kept):
    path = _path(folder)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(HEAD + "\n".join(kept) + "\n")
    os.replace(path + ".tmp", path)


def keep(folder, text, today=None):
    """Adds one thing. False if it is there already or must not be written down."""
    text = " ".join(str(text).split())[:400]
    if not text or _SECRET.search(text):
        return False
    with _lock:
        have = lines(folder)
        if _plain(f"- {text}") in {_plain(x) for x in have}:
            return False
        _write(folder, have + [f"- {today or date.today()}: {text}"])
    return True


def change(folder, old, new):
    """Replaces the line that says `old`, or takes it out when `new` is empty. Only an exact line counts."""
    with _lock:
        have = lines(folder)
        at = next((i for i, x in enumerate(have) if _plain(x) == _plain(f"- {old}") or x == old), None)
        if at is None or (new and _SECRET.search(new)):
            return False
        have[at:at + 1] = [f"- {date.today()}: {' '.join(str(new).split())[:400]}"] if new else []
        _write(folder, have)
    return True


def learn(folder, now=None, ask=None, wait=QUIET_MINUTES):
    """Reads what he said since last time and keeps what will matter later. Returns how much changed, or None if it wasn't time."""
    import coach
    now = now or datetime.now()
    data = coach._load()
    since = data.get("learnedUpTo") or ""               # the first time: everything that is still there, piece by piece
    talk = [m for m in data.get("thread", []) if m["at"] > since and m["who"] in ("me", "claude")][:120]
    his = [m for m in talk if m["who"] == "me"]
    if not his or (len(his) < MANY and now - datetime.fromisoformat(his[-1]["at"]) < timedelta(minutes=wait)):
        return None
    answer = (ask or coach.ask)(
        "You keep the long-term memory of Lucas's assistant. Below is what it holds and what was said since. Write down everything he told it that could "
        "still matter on another day: facts about him, people, likes and dislikes, accounts and usernames, how he wants things done, decisions, promises, "
        "deadlines, plans, things he asked to be done every day, and what he complained about so it doesn't happen again. One short sentence each, with the "
        "names and numbers he gave, understandable without the talk. Only what HE said, never the assistant's ideas, never guesses about him. Leave out small "
        "talk, one-off commands (pause the music, move that block), anything already there, and passwords or card numbers. His words come from a speech "
        "recognizer: write what he must have meant. If something there is now wrong, change it; if it is over, remove it.\n"
        f"Memory now:\n{brief(folder) or '(empty)'}\n\nSaid since:\n" + "\n".join(f"{m['at'][:16]} {'Lucas' if m['who'] == 'me' else 'assistant'}: {m['text'][:600]}" for m in talk)
        + '\n\nAnswer with JSON only: {"add": ["..."], "change": [{"old": "the line exactly as it is, without the date", "new": "..."}]} (new empty to remove). '
          "Empty lists are fine.", model=coach.WATCH_MODEL)
    if answer is None:
        return None
    done = sum(keep(folder, t) for t in (answer.get("add") or [])[:25] if isinstance(t, str))
    done += sum(change(folder, str(c.get("old")), str(c.get("new") or "")) for c in (answer.get("change") or [])[:10] if isinstance(c, dict) and c.get("old"))
    with coach._lock:
        data = coach._load()
        data["learnedUpTo"] = talk[-1]["at"]
        coach._save(data)
    logger.info("memory: %d kept or changed", done)
    return done
