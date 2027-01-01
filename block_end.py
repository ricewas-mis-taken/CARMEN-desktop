"""What happens when a planned block is over: done early, stopped, or out of time.

Finishing early is worth something. The time left is his, as a break nothing can be booked on, or the next work
starts now and the time turns up before the next meal instead. Not finishing isn't lost either: a few more minutes
now, or the rest gets a place later."""
import re
from datetime import datetime, timedelta

import plan_inbox


def _minute(moment):
    return moment.replace(second=0, microsecond=0)


def ended_block(title, blocks, now):
    """The block called `title` that is on now or was last."""
    found = [b for b in blocks if b["title"] == title and b["start"] <= now]
    return max(found, key=lambda b: b["start"]) if found else None


def next_block(blocks, now, work_only=False, skip_breaks=False):
    later = [b for b in blocks if b["start"] > now and not (work_only and plan_inbox.is_rest(b))
             and not (skip_breaks and b["title"].lower().startswith("break"))]
    return min(later, key=lambda b: b["start"]) if later else None


def _cut(blocks, now):
    """Copies, with whatever is still on ending now."""
    out = [dict(b) for b in blocks if plan_inbox.is_rest(b)
           or not (b["start"] <= now < b["end"] and _minute(now) <= b["start"])]
    for b in out:                    # work that began this very minute is gone altogether
        if b["start"] < now < b["end"]:
            b["end"] = _minute(now)
    return out


def break_until_next(blocks, now):
    """The time he saved, as a break up to the next block."""
    out, start = _cut(blocks, now), _minute(now)
    following = next_block(out, now)
    if following is None or following["start"] - start < timedelta(minutes=2):
        return out
    end = min(following["start"], start + timedelta(minutes=plan_inbox.MAX_BLOCK_MINUTES))
    return sorted(out + [{"id": f"earned-{now:%H%M%S}", "title": "BREAK (you earned it)", "todo": "", "sites": [],
                          "apps": [], "start": start, "end": end}], key=lambda b: b["start"])


def start_next(blocks, now):
    """(plan, the block that starts now). Everything up to the next meal moves earlier in the same order and with the
    same breaks, so the time saved lands in front of the meal. None if there is no work before one."""
    out = sorted(_cut(blocks, now), key=lambda b: b["start"])
    run = []
    for b in (b for b in out if b["start"] > now):
        if plan_inbox.is_rest(b) and not b["title"].lower().startswith("break"):
            break
        run.append(b)
    while run and plan_inbox.is_rest(run[-1]):
        run.pop()
    first = next((b for b in run if not plan_inbox.is_rest(b)), None)
    if first is None:
        return None
    gaps = [max(timedelta(0), after["start"] - before["end"]) for before, after in zip(run, run[1:])] + [timedelta(0)]
    run.remove(first)                    # a break waiting in front of it comes after it instead
    at = _minute(now)
    for b, gap in zip([first] + run, gaps):
        b["start"], b["end"] = at, at + (b["end"] - b["start"])
        at = b["end"] + gap
    return sorted(out, key=lambda b: b["start"]), first


def keep_going(block, blocks, minutes, now):
    """(plan, the new block): `minutes` more of `block` from now, what follows moves back. None if it won't fit."""
    import coach
    start = _minute(now)
    more = {**block, "id": f"{str(block['id'])[:90]}-more{now:%H%M%S}", "start": start, "end": start + timedelta(minutes=minutes)}
    new = coach.settle(_cut(blocks, now) + [more], blocks, now, more["id"])
    return (new, more) if new else None


def save(blocks, now, begin=None):
    """Writes the plan. `begin` starts without asking if he is ready: he just said so."""
    import plan_brain
    folder = plan_inbox.plan_folder()
    if begin is not None:
        plan_inbox.answer(f"{begin['id']}@{begin['start']:%H:%M}", "start", now=now)
    with plan_inbox.CHANGING:
        plan_brain.save_plan(folder, blocks, now)


def today(now=None):
    folder = plan_inbox.plan_folder()
    return plan_inbox.load_blocks(folder, now or datetime.now()) if folder else []


# --- a review block that is done is a review that is done ---

_REVIEW = re.compile(r"^usaco review:\s*(.+)$", re.I)


def _plain(name):
    return re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip().removeprefix("the ")


def problem_of(title):
    """The problem a "USACO review: X" block is for, due or not. None if there isn't exactly one."""
    import review_store
    found = _REVIEW.match(plan_inbox.plain_title(title))
    if not found:
        return None
    due = review_problem(title)
    if due:
        return due
    same = [p for topic in review_store.list_topics() for p in review_store.list_problems(topic["id"], due_only=False)
            if _plain(p["name"]) == _plain(found[1])]
    return same[0] if len(same) == 1 else None


def start_review(sessions=None):
    """The review starts with its block: the block that is running, or was already, is that review from here."""
    if sessions is None:
        import session_manager as sessions
    status = sessions.get_status()
    if not status.get("isActive") or status.get("source") not in ("plan", "task", "manual") or status.get("reviewProblemId") is not None:
        return False
    problem = problem_of(status.get("eventTitle"))
    return bool(problem) and sessions.set_review(problem)


def _was_block(entry):
    """A finished session that was a block: the plan's, or a review however it was started."""
    return entry.get("source") == "plan" or (entry.get("source") in ("task", "manual") and bool(entry.get("reviewProblemName")))


def seconds_before(title, start, day=None):
    """Time already put into the same block earlier today (it was cut in two, or got more minutes)."""
    import session_history
    import tasks_store
    day = day or start[:10]
    return sum(tasks_store.worked_seconds(e["startTime"], e["endTime"], e.get("violationLog")) + e.get("carriedSeconds", 0)
               for e in session_history.load_all()
               if _was_block(e) and e.get("eventTitle") == title and e.get("endTime")
               and str(e.get("startTime", "")).startswith(day) and e["startTime"] < start)


def review_problem(title, day=None):
    """The due review problem this block was for, so finishing the block can take it off the list. None if it isn't
    one, or he already logged it in Review."""
    import review_store
    found = _REVIEW.match(plan_inbox.plain_title(title))
    day = day or datetime.now().date()
    if not found:
        return None
    due = [p for p in review_store.problems_between(day, day) if _plain(p["name"]) == _plain(found[1])]
    return due[0] if len(due) == 1 else None


def log_review(problem, entry, alone):
    import review_store
    import tasks_store
    seconds = tasks_store.worked_seconds(entry["startTime"], entry["endTime"], entry.get("violationLog"))
    seconds += entry.get("carriedSeconds", 0) + seconds_before(entry.get("eventTitle"), entry["startTime"])
    return review_store.finish_review_for_problem(problem["id"], seconds, self_solved=alone,
                                                  started_at=datetime.fromisoformat(entry["startTime"]))


def last_session():
    import session_history
    plans = [e for e in session_history.load_all() if _was_block(e) and e.get("endTime")]
    return max(plans, key=lambda e: e["endTime"]) if plans else None
