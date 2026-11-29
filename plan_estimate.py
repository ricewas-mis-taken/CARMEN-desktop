"""How long a plan line will really take, worked out from what Carmen already knows instead of a flat guess.

plan_ml learns from the minutes you type. This looks at the rest of the app first:

1. Reviews. "finish all reviews", "do my chem reviews", "5 reviews": counts the problems actually due that day
   (only one topic's if a topic is named), and adds up how long each one usually takes you (week_plan's
   per-problem estimate, which leans on each problem's own timed attempts and how shaky the last one was).
2. One of your tasks. A line that names a task ("math homework" when you have a task called Math): what is
   left of that task's goal for the day, or else how long your sessions on it usually last.
3. Counted work. "read 20 pages", "3 chapters", "10 problems": the count times a per-item figure.

Each answer says why, in plain words, so the plan can show where a number came from. Returns None when none of
these applies, and plan_ml's own estimate is used. No Qt here so it can be tested."""
import math
import re
from datetime import date, datetime

_WORD = re.compile(r"[a-z0-9']+")
_NUMBER = re.compile(r"\b(\d{1,3})\s+([a-z]+)")

REVIEW_WORDS = {"review", "reviews", "reviewing", "flashcards", "flashcard", "anki", "revise", "revision"}
ALL_WORDS = {"all", "every", "finish", "clear", "due", "remaining", "rest", "my"}
SWITCH_MINUTES = 1.0          # moving from one review to the next
TASK_MATCH = 0.6              # share of a task name's words a line must contain to count as that task
MIN_MINUTES, MAX_MINUTES = 5, 480

# minutes per item, for counted work with no history to go on
PER_ITEM = {
    "page": 3, "pages": 3, "chapter": 40, "chapters": 40, "problem": 12, "problems": 12, "question": 4,
    "questions": 4, "exercise": 10, "exercises": 10, "email": 4, "emails": 4, "lecture": 60, "lectures": 60,
    "video": 15, "videos": 15, "flashcard": 0.5, "flashcards": 0.5, "card": 0.5, "cards": 0.5, "slide": 2,
    "slides": 2, "paragraph": 8, "paragraphs": 8, "worksheet": 30, "worksheets": 30, "lab": 60, "labs": 60,
}
_STOP = {"the", "a", "an", "my", "to", "for", "and", "of", "on", "do", "work", "finish", "start", "some"}


def _words(text):
    return _WORD.findall((text or "").lower())


def _round5(minutes):
    return int(max(MIN_MINUTES, min(MAX_MINUTES, 5 * math.ceil(minutes / 5))))


def _plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


# --- reviews ------------------------------------------------------------------------------------------------

def _is_review_line(words):
    return bool(set(words) & REVIEW_WORDS)


def _review_estimate(text, words, day):
    import review_store
    import week_plan
    problems = review_store.problems_between(day, day)
    topics = review_store.list_topics()
    named = [t for t in topics if set(_words(t["name"])) - _STOP and set(_words(t["name"])) - _STOP <= set(words)]
    if named:
        ids = {t["id"] for t in named}
        problems = [p for p in problems if p.get("topicId") in ids]
    count = None
    for number, noun in _NUMBER.findall(text.lower()):
        if noun in REVIEW_WORDS or noun in ("problems", "problem", "cards"):
            count = int(number)
    if count is not None:
        problems = problems[:count]
    where = f" in {named[0]['name']}" if len(named) == 1 else ""
    if not problems:
        if count:
            history = review_store.all_session_history()
            each = week_plan.typical_minutes(history)
            return {"minutes": _round5(count * (each + SWITCH_MINUTES)), "kind": "review",
                    "why": f"{_plural(count, 'review')} at about {round(each)} min each"}
        return {"minutes": MIN_MINUTES, "kind": "review",
                "why": f"Nothing is due{where} {'today' if day == date.today() else 'that day'}"}
    history = review_store.all_session_history()
    typical = week_plan.typical_minutes(history)
    total = sum(week_plan.expected_minutes(p["id"], history, typical) + SWITCH_MINUTES for p in problems)
    timed = sum(1 for p in problems if history.get(p["id"]))
    basis = ("from how long each one took you before" if timed == len(problems)
             else f"{timed} timed before, the rest at your usual {round(typical)} min" if timed
             else f"at your usual {round(typical)} min each")
    return {"minutes": _round5(total), "kind": "review",
            "why": f"{_plural(len(problems), 'review')} due{where}, {basis}"}


# --- one of your tasks --------------------------------------------------------------------------------------

def match_task(text, tasks=None):
    """The task this line is about, or None: every meaningful word of the task's name appears in the line
    (or most of them, for a longer name). The longest name wins, so "Math homework" beats "Math"."""
    import tasks_store
    tasks = tasks if tasks is not None else [t for t in tasks_store.load_tasks() if not t.get("archived")]
    words = set(_words(text))
    best, best_len = None, 0
    for task in tasks:
        name = [w for w in _words(task.get("name")) if w not in _STOP] or _words(task.get("name"))
        if not name:
            continue
        hits = sum(1 for w in name if w in words or any(x.startswith(w) or w.startswith(x) for x in words if len(x) > 3 and len(w) > 3))
        if hits / len(name) >= TASK_MATCH and (hits > best_len):
            best, best_len = task, hits
    return best


def _usual_session_minutes(task_id, sessions):
    import tasks_store
    lengths = []
    for entry in reversed(sessions):
        if entry.get("eventId") != task_id or not entry.get("startTime") or not entry.get("endTime"):
            continue
        seconds = tasks_store.worked_seconds(entry["startTime"], entry["endTime"], entry.get("violationLog"))
        if seconds >= 5 * 60:
            lengths.append(seconds / 60)
        if len(lengths) >= 12:
            break
    if not lengths:
        return None, 0
    lengths.sort()
    mid = len(lengths) // 2
    median = lengths[mid] if len(lengths) % 2 else (lengths[mid - 1] + lengths[mid]) / 2
    return median, len(lengths)


def _task_estimate(task, day, sessions=None):
    import session_history
    import tasks_store
    sessions = sessions if sessions is not None else session_history.load_all()
    name = task.get("name") or "this task"
    result = {"kind": "task", "taskId": task["id"]}
    if tasks_store.is_scheduled_on(task, day) and not tasks_store.is_period_task(task):
        need = tasks_store.required_minutes_for_date(task, day)
        done = tasks_store.logged_seconds_for_date(task, day, sessions) / 60 if day == date.today() else 0
        left = need - done
        if left >= MIN_MINUTES:
            return {**result, "minutes": _round5(left),
                    "why": (f"{name}: {round(left)} min left of today's {round(need)} min goal" if done >= 1
                            else f"{name}: its {round(need)} min goal for the day")}
    usual, count = _usual_session_minutes(task["id"], sessions)
    if usual:
        return {**result, "minutes": _round5(usual),
                "why": f"{name}: your usual session, from your last {_plural(count, 'one')}"}
    return None


# --- counted work -------------------------------------------------------------------------------------------

def _counted_estimate(text):
    for number, noun in _NUMBER.findall(text.lower()):
        per = PER_ITEM.get(noun)
        if per and int(number) > 0:
            n = int(number)
            return {"minutes": _round5(n * per), "kind": "counted",
                    "why": f"{n} {noun} at about {per:g} min each"}
    return None


# --- the whole estimate -------------------------------------------------------------------------------------

def estimate(text, day=None, tasks=None, sessions=None):
    """{"minutes", "why", "kind", "taskId"?} for a plan line, or None to fall back on plan_ml."""
    day = day or date.today()
    words = _words(text)
    if not words:
        return None
    try:
        if _is_review_line(words):
            return _review_estimate(text, words, day)
        task = match_task(text, tasks)
        if task is not None:
            found = _task_estimate(task, day, sessions)
            counted = _counted_estimate(text)
            if counted:
                return {**counted, "taskId": task["id"]}
            if found:
                return found
            return {"minutes": None, "kind": "task", "taskId": task["id"], "why": None}
        return _counted_estimate(text)
    except Exception:                       # an estimate must never break planning
        from calendar_log import logger
        logger.exception("plan_estimate.estimate failed for %r", text)
        return None
