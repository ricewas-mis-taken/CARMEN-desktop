"""What Claude said it would do, and what he wants to be reminded of: at a time, or when something happens (a Claude chat is
finished, his block ends, a program opens or closes). Kept on this computer, done when it is so far."""
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta

import paths

STATE_PATH = paths.private_path("later.json")
LATE_HOURS = 6                   # the computer was off: after this it is only said, not done
GIVE_UP_HOURS = 24               # something that never happened
CHAT_SECONDS = 8                 # how often a chat is looked at
IDLE_LOOKS = 2                   # looks in a row that it isn't working: then the chat is done
EVENTS = {"chat_done": "when Claude is done", "block_end": "when your block ends", "app_opens": "when {app} opens", "app_closes": "when {app} closes"}
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_looked = {"at": 0.0}


def _load():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return [d for d in data if isinstance(d, dict) and d.get("what") and (d.get("at") or d.get("when") in EVENTS)]
    except (OSError, ValueError, TypeError):
        return []


def _save(data):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


def _time(at, now):
    if "T" in at:
        return datetime.fromisoformat(at)
    when = datetime.combine(now.date(), datetime.strptime(at, "%H:%M").time())
    return when + timedelta(days=1) if when < now - timedelta(minutes=1) else when


def _keep(item):
    with _lock:
        _save((_load() + [{**item, "what": " ".join(str(item["what"]).split())[:400]}])[-50:])


def add(at, what, now=None, remind=False):
    """`at`: "19:28", today or else tomorrow, or "2027-01-02T09:00". `remind`: he only wants to hear it, nothing is done."""
    when = _time(at, now or datetime.now())
    _keep({"at": when.isoformat(), "what": what, **({"remind": True} if remind else {})})
    return when


def add_when(event, what, app="", now=None, status=None, chats=None):
    """When something happens instead of at a time. Returns how to call that."""
    if event not in EVENTS:
        raise ValueError(f"I can't wait for {event}; I can for: {', '.join(EVENTS)}")
    if event.startswith("app_") and not app:
        raise ValueError("which app?")
    if event == "block_end":
        status = status or _status()
        if not status.get("isActive"):
            raise ValueError("no block is running, so give me a time")
    if event == "chat_done":         # the ones working right now, each by name: nothing of what is on the screen says which
        busy = [(key, row.get("name") or "Claude") for key, row in (chats or _chats)().items() if row.get("status") == "busy"]
        if not busy:
            raise ValueError("no Claude chat is working right now")
        for key, name in busy:
            line = f"your {name} chat is finished" if re.search(r"(?:finished|done)\W*$", what) else f"{what} ({name} is finished)"
            _keep({"when": event, "what": line, "chat": key, "since": (now or datetime.now()).isoformat(), "remind": True})
        return "when " + " and ".join(name for _key, name in busy) + (" is done" if len(busy) == 1 else " are done")
    _keep({"when": event, "what": what, "app": str(app)[:60], "since": (now or datetime.now()).isoformat(), "remind": True,
           **({"block": status.get("sessionId") or status.get("eventTitle") or ""} if event == "block_end" else {})})
    return EVENTS[event].format(app=app)


def waiting():
    return sorted(_load(), key=lambda d: d.get("at") or "z")


def words():
    """All of it, for when he asks."""
    return "\n".join(f"{datetime.fromisoformat(d['at']):%a %H:%M}" + f": {d['what']}" if d.get("at") else f"{EVENTS[d['when']].format(app=d.get('app'))}: {d['what']}"
                     for d in waiting()) or "nothing is waiting"


def drop(what):
    """Takes back what sounds like that. Returns it."""
    wanted = set(re.findall(r"\w+", str(what).lower()))
    with _lock:
        data = _load()
        best = max(data, key=lambda d: len(wanted & set(re.findall(r"\w+", d["what"].lower()))), default=None)
        if best is None or not wanted & set(re.findall(r"\w+", best["what"].lower())):
            raise ValueError("nothing like that is waiting")
        data.remove(best)
        _save(data)
    return best["what"]


# --- has it happened? ---

def _status():
    import session_manager
    return session_manager.get_status()


def _apps():
    import window_tracker
    return [str(a.get("process_name") or "") for a in window_tracker.list_running_apps()]


def _chats():
    """{session id: row} of the Claude chats with a process, each with "name" and "status". Asked from Claude Code itself,
    so no window is looked at or touched. ValueError when it can't be asked, which is not the same as finished."""
    import mission
    rows = json.loads(mission._claude(["agents", "--json"], seconds=30))
    return {r["sessionId"]: r for r in rows if r.get("sessionId")}


def _happened(d, apps, status, chats):
    """True, False, or a changed entry that has to be kept."""
    import process_aliases
    event = d["when"]
    if event == "block_end":
        now = status()
        return not now.get("isActive") or (now.get("sessionId") or now.get("eventTitle") or "") != d.get("block")
    if event.startswith("app_"):
        there = any(process_aliases.same_process(a, d["app"]) or d["app"].lower() in a.lower() for a in apps())
        if event == "app_opens":
            return there and bool(d.get("seen")) or (False if d.get("seen") or there else {**d, "seen": True})      # one that is open has to close first
        return not there if d.get("seen") or not there else {**d, "seen": True}
    if (chats().get(d.get("chat")) or {}).get("status") == "busy":
        return {**d, "idle": 0}
    idle = int(d.get("idle") or 0) + 1                       # it can pause for a moment between two steps
    return True if idle >= IDLE_LOOKS else {**d, "idle": idle}


def _events(now, apps, status, chats):
    """The entries whose moment has come, taken off the list."""
    due, asked = [], []

    def once():                                              # one question to Claude Code for all of them
        if not asked:
            asked.append(chats())
        return asked[0]
    look = time.monotonic() - _looked["at"] >= CHAT_SECONDS
    for d in [d for d in _load() if d.get("when")]:
        if d["when"] == "chat_done" and not look:
            continue
        try:
            if now - datetime.fromisoformat(d["since"]) > timedelta(hours=GIVE_UP_HOURS):
                is_so, d = True, {**d, "what": f"{d['what']} (I stopped waiting for it: {EVENTS[d['when']].format(app=d.get('app'))} never came)", "old": d}
            else:
                is_so = _happened(d, apps, status, once)
        except Exception as e:
            logger.info("can't tell yet: %s", e)
            continue
        finally:
            if d["when"] == "chat_done":
                _looked["at"] = time.monotonic()
        with _lock:
            data, old = _load(), d.pop("old", d)
            if old not in data:
                continue                                     # taken back meanwhile
            if isinstance(is_so, dict):
                data[data.index(old)] = is_so
                _save(data)
            elif is_so:
                data.remove(old)
                _save(data)
                due.append(d)
    return due


def tick(do, say, now=None, remind=None, apps=_apps, status=_status, chats=_chats):
    """Does what is due. `do(text)` returns what to tell him, `remind(text)` is for what he only wants to hear."""
    now = now or datetime.now()
    with _lock:
        data = _load()
        due = [d for d in data if d.get("at") and datetime.fromisoformat(d["at"]) <= now]
        if due:
            _save([d for d in data if d not in due])
    for d in due + _events(now, apps, status, chats):
        if d.get("remind"):
            (remind or say)(f"Reminder: {d['what']}")
            continue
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


# --- "remind me to take the pizza out in ten minutes", without Claude ---

_COUNT = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15,
          "twenty": 20, "twenty five": 25, "thirty": 30, "forty": 40, "forty five": 45, "sixty": 60, "half an": 0.5}
_N = r"(\d{1,3}|" + "|".join(sorted(_COUNT, key=len, reverse=True)) + r")"
_IN = re.compile(rf"\bin (?:about )?{_N} ?(second|sec|minute|min|hour|hr)s?\b", re.I)
_TIMER = re.compile(rf"^(?:can you |please |could you )*(?:set|start|put) (?:me )?(?:a |an )?(?:timer|alarm) (?:for |of )?{_N} ?(second|sec|minute|min|hour|hr)s?(?: (?:for|to) (.+?))?(?: please)?\W*$", re.I)
_AT = re.compile(r"\bat (\d{1,2})(?::(\d{2}))? ?(a\.?m\.?|p\.?m\.?)?(?=\W|$)", re.I)
_START = re.compile(r"^(?:hey |ok |okay |can you |could you |please |just )*remind me\b", re.I)
_WHENS = ((r"(?:when|once|after|as soon as) (?:this |the |my |that |your )?(?:claude(?:'s)? |desktop |code )*(?:chat|claude|conversation|instance|session in claude|response|answer)(?: code| desktop)?(?: chat)?(?: is| has|'s)? (?:been )?(?:done|finished|finishes|ends|ended|over|complete[d]?|ready)", "chat_done"),
          (r"(?:when|once|after|as soon as) (?:this |the |my )?(?:block|session|focus session)(?: is| has|'s)? (?:been )?(?:done|finished|finishes|ends|ended|over)", "block_end"))


def _minutes(count, unit):
    n = float(_COUNT.get(count.lower(), count if count[0].isdigit() else 0))
    return n / 60 if unit.lower().startswith("sec") else n * 60 if unit.lower().startswith("h") else n


def parse(text, now=None):
    """("at", datetime, what) or ("when", event, what), or None when it takes thinking."""
    now, said = now or datetime.now(), " ".join(str(text or "").split())
    if m := _TIMER.match(said):
        return "at", now + timedelta(minutes=_minutes(m[1], m[2])), m[3] or f"your {m[1]} {m[2]} timer is up"
    if not _START.match(said) or len(said) > 200:
        return None
    rest = _START.sub("", said).strip(" ,.")

    def what(found):
        left = re.sub(r"^(?:to|that|about)\b|\b(?:to|that|about|and)$", "", (rest[:found.start()] + " " + rest[found.end():]).strip(" ,.")).strip(" ,.")
        left = re.sub(r"^(?:to|that|about) ", "", left)
        return " ".join(left.split())
    for pattern, event in _WHENS:
        if m := re.search(pattern, rest, re.I):
            return "when", event, what(m) or ("the chat is finished" if event == "chat_done" else "your block is over")
    if m := _IN.search(rest):
        return ("at", now + timedelta(minutes=_minutes(m[1], m[2])), what(m)) if what(m) else None
    if (m := _AT.search(rest)) and what(m) and not re.search(r"\b(?:tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next|every)\b", rest, re.I):
        hour, minute, half = int(m[1]), int(m[2] or 0), (m[3] or "").lower()[:1]
        if hour > 23 or minute > 59 or half and not 1 <= hour <= 12:
            return None
        hours = [hour % 12 + (12 if half == "p" else 0)] if half else [hour] if hour > 12 or hour == 0 else [hour % 12, hour % 12 + 12]
        times = [datetime.combine(now.date(), datetime.min.time()) + timedelta(days=d, hours=h, minutes=minute) for d in (0, 1) for h in hours]
        return "at", min(t for t in times if t > now), what(m)
    return None


def remind(kind, when, what, now=None):
    """Keeps it and says so in a few words."""
    now = now or datetime.now()
    if kind == "when":
        return f"I'll tell you {add_when(when, what, now=now)}"
    add(when.isoformat(), what, now, remind=True)
    return f"I'll remind you at {when:%H:%M}" + ("" if when.date() == now.date() else " tomorrow")
