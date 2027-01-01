"""The things he asked for in one go, and how far Claude is with them. qt_ui/work_panel.py shows it on the left of the screen."""
import logging
import threading

MOST = 20
logger = logging.getLogger(__name__)
_lock = threading.RLock()
_items = []                      # [{"text", "state": "waiting" | "doing" | "done" | "failed" | "left", "note"}]
owner = None                     # the thread that works through it
listener = None                  # called without arguments after every change, on whatever thread made it


def items():
    with _lock:
        return [dict(i) for i in _items]


def _changed():
    if listener:
        try:
            listener()
        except Exception:
            logger.exception("the list could not be shown")


def start(texts, mine=True):
    """A new list; the first thing is being done already."""
    global owner
    with _lock:
        _items[:] = [{"text": " ".join(str(t).split())[:120], "state": "waiting", "note": ""} for t in texts if str(t).strip()][:MOST]
        if mine:
            owner = threading.get_ident()
        _next()
    _changed()


def add(texts):
    with _lock:
        _items.extend({"text": " ".join(str(t).split())[:120], "state": "waiting", "note": ""} for t in texts if str(t).strip())
        del _items[MOST:]
        _next()
    _changed()


def _next():
    if not any(i["state"] == "doing" for i in _items):
        for i in _items:
            if i["state"] == "waiting":
                i["state"] = "doing"
                return


def mark(number, state, note=""):
    """`number` counts from 1. What isn't on the list is ignored."""
    with _lock:
        if not isinstance(number, int) or not 1 <= number <= len(_items):
            return
        if state == "doing":
            for i in _items:
                if i["state"] == "doing":
                    i["state"] = "waiting"
        _items[number - 1].update(state=state, note=" ".join(str(note).split())[:140])
        _next()
    _changed()


def open_items():
    """[(number, text)] of what isn't finished."""
    with _lock:
        return [(n, i["text"]) for n, i in enumerate(_items, 1) if i["state"] in ("waiting", "doing")]


def active():
    return owner is not None and bool(open_items())


def over(state="left"):
    """Nothing more happens to it: what is still open was not done."""
    global owner
    with _lock:
        for i in _items:
            if i["state"] in ("waiting", "doing"):
                i["state"] = state
        owner = None
    _changed()


def label(a):
    """What an action is, in words, for when Claude didn't write the list itself."""
    what = str(a.get("do") or "").replace("_", " ").replace("board", "to the board" if a.get("do") == "add_board" else "board").strip()
    about = next((str(a[k]) for k in ("title", "name", "query", "text", "app", "url", "topic", "what", "domain") if a.get(k)), "")
    return f"{what.capitalize()}: {about}"[:120] if about else what.capitalize()
