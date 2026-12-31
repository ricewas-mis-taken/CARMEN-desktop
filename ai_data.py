"""Read-only summaries of Carmen's data, for an AI to give advice from (ai_mcp.py and the copy button).

It reads the files directly and imports none of the stores: opening a store can migrate, settle or create
files, and an assistant asking a question must never change anything. Left out on purpose: sign-in tokens
and settings, blocklists and allowed sites, links and photos."""
import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import paths


def _load(name, default):
    try:
        with open(paths.private_path(name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


EVERYTHING = 100_000          # days: far enough back to mean "all of it", with no cut on list lengths


def _cut(rows, days, limit):
    return rows if days >= EVERYTHING else rows[:limit]


def _dicts(value):
    """The records in a list; anything else a damaged or half-synced file holds is skipped."""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _dict(value):
    return value if isinstance(value, dict) else {}


def _rows(sql, args=()):
    try:
        address = Path(paths.private_path("calendar.db")).resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(address, uri=True)
        try:
            connection.row_factory = sqlite3.Row
            return [dict(r) for r in connection.execute(sql, args)]
        finally:
            connection.close()
    except sqlite3.Error:
        return []


def _first_day(days, today):
    if days >= EVERYTHING:
        return "0000-00-00"
    return (today - timedelta(days=max(1, min(days, 365)) - 1)).isoformat()


def _minutes(seconds):
    return round(seconds / 60)


def _worked(entry, day=None):
    """Seconds from start to end, without the pauses; with `day`, only the part that fell on that date."""
    try:
        start = datetime.fromisoformat(entry["startTime"])
        end = datetime.fromisoformat(entry["endTime"])
        low, high = start, end
        if day:
            midnight = datetime.fromisoformat(day)
            low, high = max(start, midnight), min(end, midnight + timedelta(days=1))
        total, cursor, paused = 0.0, start, False
        events = sorted((e for e in entry.get("violationLog") or [] if e.get("kind") in ("pause", "resume")),
                        key=lambda e: e["timestamp"])
        for at, kind in [(datetime.fromisoformat(e["timestamp"]), e["kind"]) for e in events] + [(end, None)]:
            if cursor < at <= end:
                if not paused:
                    total += max(0.0, (min(at, high) - max(cursor, low)).total_seconds())
                cursor = at
            paused = kind == "pause"
        return int(total)        # whole seconds per session, as Carmen counts them
    except (KeyError, TypeError, ValueError):
        return 0.0


def _history(days, today):
    first = _first_day(days, today)
    return [e for e in _dicts(_load("session_history.json", []))
            if str(e.get("endTime") or e.get("startTime", ""))[:10] >= first]


def sessions(days=14, today=None):
    """Focus sessions, newest first, with totals. "beside" entries are timed inside another session."""
    entries = _history(days, today or date.today())
    listed = [{
        "start": str(e.get("startTime", ""))[:16],
        "name": e.get("eventTitle") or e.get("reviewProblemName") or "Focus session",
        "kind": e.get("source") or "manual",
        "minutes": _minutes(_worked(e)),
        "lock": e.get("lockMode"),
        "violations": e.get("violationCount", 0),
        "ended": e.get("endType"),
        **({"stoppedBecause": e["reason"]} if e.get("reason") else {}),
        **({"insideAnotherSession": True} if e.get("beside") else {}),
    } for e in entries]
    counted = [s for s in listed if not s.get("insideAnotherSession")]
    return {"days": days, "totalMinutes": _minutes(sum(_worked(e) for e in entries if not e.get("beside"))), "count": len(counted),
            "violations": sum(s["violations"] or 0 for s in counted),
            "sessions": _cut(sorted(listed, key=lambda s: s["start"], reverse=True), days, 200)}


def tasks(days=14, today=None):
    """Recurring tasks with their goals and the minutes actually worked on each."""
    today = today or date.today()
    first, entries = _first_day(days, today), _history(days, today)
    result = []
    for task in _dicts(_load("tasks.json", {}).get("tasks")):
        if task.get("isDeleted") or task.get("archived"):
            continue
        by_day = {}
        for e in entries:
            # What Carmen counts: this task's own sessions and its reviews, not ones timed inside another.
            if e.get("source") in ("task", "review", "plan") and e.get("eventId") == task.get("id") and not e.get("beside"):
                for day in {str(e.get("startTime"))[:10], str(e.get("endTime"))[:10]}:
                    if day >= first and _worked(e, day):
                        by_day[day] = by_day.get(day, 0) + _worked(e, day)
        result.append({"name": task.get("name"), "targetMinutes": task.get("targetMinutes"),
                       "repeats": task.get("recurrence"), "weekdays": task.get("weekdays") or None,
                       "minutesByDay": {d: _minutes(s) for d, s in sorted(by_day.items())}})
    return result


def board(today=None, days=14):
    """The Board's open items, what was finished lately, and QuickNote."""
    first = _first_day(days, today or date.today())
    items = [t for t in _dicts(_load("board.json", {}).get("tasks")) if not t.get("isDeleted")]

    def row(t):
        return {"name": t.get("name"), "importance": t.get("importance"), "tags": t.get("tags") or [],
                "added": str(t.get("createdAt", ""))[:10], "plannedFor": t.get("plannedFor"),
                "due": t.get("nextDueDate"), "notes": t.get("descriptionText") or None}

    return {"open": sorted((row(t) for t in items if not t.get("finished")),
                           key=lambda r: -r["importance"] if isinstance(r["importance"], (int, float)) else 0),
            "recentlyFinished": [t.get("name") for t in items
                                     if t.get("finished") and str(t.get("finishedAt", ""))[:10] >= first],
            "quickNotes": _load("quicknote.json", {}).get("items") or []}


def reviews(days=30, today=None):
    """Review problems (spaced repetition) and the attempts made lately."""
    today = today or date.today()
    problems = _rows(
        "SELECT p.name, t.name AS topic, s.name AS category, p.stars AS difficulty_of_5, p.review_count,"
        " p.next_review_date, p.fastest_time_seconds FROM review_problems p"
        " JOIN review_topics t ON t.id = p.topic_id JOIN review_subjects s ON s.id = p.subject_id"
        " WHERE p.is_deleted = 0 AND COALESCE(p.out_of_rotation, 0) = 0 ORDER BY p.next_review_date")
    attempts = _rows(
        "SELECT p.name, a.started_at, a.duration_seconds, a.self_solved, a.shakiness FROM review_sessions a"
        " JOIN review_problems p ON p.id = a.problem_id WHERE a.is_deleted = 0 AND a.started_at >= ?"
        " ORDER BY a.started_at DESC LIMIT ?", (_first_day(days, today), -1 if days >= EVERYTHING else 200))
    return {"total": len(problems),
            "dueNow": [p for p in problems if str(p["next_review_date"] or "9999")[:10] <= today.isoformat()],
            "problems": _cut(problems, days, 300), "recentAttempts": attempts}


def screen_time(days=7, today=None):
    """Minutes per app and website per day, for every computer that syncs."""
    first = _first_day(days, today or date.today())

    def trim(table):
        times = [(name, s) for name, s in _dict(table).items() if isinstance(s, (int, float)) and s >= 60]
        return {name: _minutes(s) for name, s in sorted(times, key=lambda i: -i[1])}

    def of(day_table):
        return {day: {"apps": trim(v.get("apps", {})), "websites": trim(v.get("domains", {}))}
                for day, v in sorted((d, _dict(t)) for d, t in _dict(day_table).items()) if day >= first}

    result = {"This computer": of(_load("screentime.json", {}))}
    for entry in _dicts(list(_load("screentime_remote.json", {}).values())):
        result[entry.get("name") or "Other computer"] = of(entry.get("days", {}))
    return result


def plans(days=14, today=None):
    """Day plans and how much of each got done (includes tomorrow's)."""
    today = today or date.today()
    first, last = _first_day(days, today), (today + timedelta(days=1)).isoformat()
    return {day: [{"text": i.get("text"), "kind": i.get("kind"), "minutes": i.get("minutes"),
                   "done": bool(i.get("done"))} for i in _dicts(_dict(plan).get("items"))]
            for day, plan in sorted(_dict(_load("plans.json", {}).get("days")).items()) if first <= day <= last}


def score(days=14, today=None):
    """Carmen's 0-1000 score and what changed it."""
    events = [e for e in _dicts(_load("score.json", {}).get("events"))
              if not e.get("isDeleted") and isinstance(e.get("points"), (int, float))
              and isinstance(e.get("date"), str)]
    total = 500
    for e in sorted(events, key=lambda e: (e["date"], str(e.get("key")))):
        total = max(0, min(1000, total + e["points"]))
    first = _first_day(days, today or date.today())
    return {"score": total, "of": 1000,
            "changes": [{"date": e["date"], "points": e["points"], "why": e.get("note") or e.get("kind")}
                        for e in events if e["date"] >= first]}


def calendar(today=None, days=7):
    """Calendar events from a week ago onwards; repeating ones are listed once with their rule."""
    first = _first_day(days, today or date.today())
    return _rows("SELECT title, start, end, rrule AS repeats FROM events WHERE deleted_at IS NULL"
                 " AND (start >= ? OR rrule IS NOT NULL) ORDER BY start LIMIT ?", (first, -1 if days >= EVERYTHING else 200))


ADVICE_PROMPT = (
    "Below is my data from Carmen Focus, my focus and study app. Look for patterns (when I focus well, what I put"
    " off, what distracts me, which reviews I am falling behind on) and give me specific advice for the next few"
    " days. Say when the data is too thin to tell.")


def summary_text(days=7, today=None):
    """One block of text to paste into any chatbot. A week is the short version (only the reviews that are
    due); longer ranges add every problem and attempt, and EVERYTHING cuts nothing."""
    review = reviews(days, today)
    parts = {
        "Score": score(days, today), "Focus sessions": sessions(days, today), "Recurring tasks": tasks(days, today),
        "Day plans": plans(days, today), "To-do board": board(today, max(days, 14)),
        "Reviews due" if days <= 7 else "Reviews": review["dueNow"] if days <= 7 else review,
        "Screen time (minutes)": screen_time(days, today), "Calendar": calendar(today, max(days, 7)),
    }
    body = "\n\n".join(f"## {title}\n{json.dumps(value, ensure_ascii=False, separators=(',', ':'))}"
                       for title, value in parts.items())
    span = "All history." if days >= EVERYTHING else f"Last {days} days."
    return f"{ADVICE_PROMPT}\n\nToday is {(today or date.today()).isoformat()}. {span}\n\n{body}\n"
