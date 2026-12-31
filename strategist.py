"""The part that thinks about where he is going, not about which tab is open.

Once a week (Sunday evening, or the next time the computer is on) Claude reads the whole brain and the real hours, and
writes "Strategy YYYY-MM-DD.md": where each goal really stands, the few moves that matter this week, what to stop
doing. It then fits the coming days to that. Everything else that talks to him (coach, chat, daily check) gets the
newest one, so it knows what a block is for and what skipping it costs."""
import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta

import plan_brain
import plan_inbox

WEEKLY = (6, 17)                 # Sunday, from 17:00
MAX_CHARS = 3500
RETRY_SECONDS = 1800
_NAME = re.compile(r"^Strategy (\d{4}-\d\d-\d\d)\.md$")
# where the time of a block goes, first match wins
GOALS = (("USACO", r"\busaco\b"), ("TypeSense", r"\btypesense\b|\bgsdsef\b"), ("ExploraVision", r"\bexploravision\b"),
         ("COSMOS", r"\bcosmos\b"), ("CARMEN", r"\bcarmen\b"), ("Chinese", r"\bchinese\b|\banki\b"),
         ("School", r"\bschool|homework|\bhw\b|physics|calc|english|romeo|essay|quiz|exam|final|packet|\bcsp\b|\bens\b"))
logger = logging.getLogger(__name__)
_tried = {"at": None}


def goal_of(title):
    return next((name for name, words in GOALS if re.search(words, str(title or ""), re.I)), None)


def newest(folder):
    """(date text, note text) of the newest strategy, or None."""
    names = sorted(n for n in plan_brain.notes(folder) if _NAME.match(n)) if folder else []
    return (_NAME.match(names[-1])[1], plan_brain.read_note(folder, names[-1])) if names else None


def brief(folder):
    """What the coach and the chat are told, short enough to send every time."""
    found = newest(folder)
    return found[1].strip()[:MAX_CHARS] if found else ""


def hours(folder, now, history=None):
    """{goal: {"last 7 days", "the 7 before", "next 7 days"}} in hours, from what he did and what is planned."""
    import session_history
    import tasks_store
    out = {}

    def add(title, column, minutes):
        goal = goal_of(title)
        if goal and minutes > 0:
            row = out.setdefault(goal, {"last 7 days": 0, "the 7 before": 0, "next 7 days": 0})
            row[column] += minutes / 60
    for e in session_history.load_all() if history is None else history:
        if not e.get("startTime") or not e.get("endTime") or e.get("beside"):
            continue
        age = now - datetime.fromisoformat(e["startTime"])
        column = "last 7 days" if age <= timedelta(days=7) else "the 7 before" if age <= timedelta(days=14) else None
        if column:
            add(e.get("eventTitle"), column, tasks_store.worked_seconds(e["startTime"], e["endTime"], e.get("violationLog")) / 60)
    for n in range(8):
        day = now if n == 0 else (now + timedelta(days=n)).replace(hour=0, minute=0)
        for b in plan_inbox.load_blocks(folder, day):
            if not plan_inbox.is_rest(b) and b["end"] > now:
                add(b["title"], "next 7 days", (b["end"] - max(b["start"], now)).total_seconds() / 60)
    return {goal: {k: round(v, 1) for k, v in row.items()} for goal, row in out.items()}


def dodged(now, history=None):
    """Work he stopped, ended early without finishing, or barely touched twice or more in a week: {name: times}."""
    import session_history
    count = {}
    for e in session_history.load_all() if history is None else history:
        if e.get("source") != "plan" or not e.get("startTime") or now - datetime.fromisoformat(e["startTime"]) > timedelta(days=7):
            continue
        reason = str(e.get("reason") or "")
        if reason and reason != plan_inbox.MOVED and not reason.startswith(("done early", plan_inbox.RAN_OVER)):
            name = plan_inbox.plain_title(e.get("eventTitle"))
            count[name] = count.get(name, 0) + 1
    return {name: times for name, times in count.items() if times >= 2}


def due(folder, now):
    """True once a new week's strategy should be written."""
    if not folder:
        return False
    back = (now.weekday() - WEEKLY[0]) % 7
    last = (now - timedelta(days=back)).replace(hour=WEEKLY[1], minute=0, second=0, microsecond=0)
    if last > now:
        last -= timedelta(days=7)
    found = newest(folder)
    return found is None or found[0] < f"{last:%Y-%m-%d}"


def question(folder, now):
    day = f"{now:%Y-%m-%d}"
    return (
        f"Now: {now:%A} {day} {now:%H:%M}. This is not a chat message. You are doing the weekly strategy for Lucas: not what is due, "
        "but whether this week moves him toward the life he wants. The aim is a top college without burning out, with friends and "
        "a life. Rest and friends are part of the plan, not what is left over.\n\n"
        "1. Read every note in this folder that matters: Goals, the newest Roadmap, Classes and grades, Deadlines, Routine, "
        "TypeSense, last week's Strategy, and this week's Lesson, Coach, Chat, Log and Update notes. Newest wins.\n"
        f"2. The real numbers, in hours: {json.dumps(hours(folder, now))}\n"
        f"   Work he keeps stopping or dodging this week: {json.dumps(dodged(now))}\n"
        f"3. Write the file 'Strategy {day}.md', at most 450 words, plain English, exactly these headings:\n"
        "# Strategy (date)\n## Where you really are (one line per goal: the honest position, with a number, and on track or not)\n"
        "## The moves that matter (at most 3, ordered. Each: what, why it matters more than the rest, and what 'done' looks like "
        "by next Sunday)\n## Stop or shrink (what costs time and moves nothing; name it)\n"
        "## What you're avoiding (only if the notes show it, and the smallest first step)\n"
        "## Rest (the evening or day that stays free, and with whom if known)\n"
        "## Wrong if (what you'd have to see to change this plan)\n"
        "Compare with last week's moves: say which happened. Think ahead 4 to 8 weeks and work backwards from the hard dates. "
        "If one of his own rules is hurting his goal, say so and give the case, but keep to the rule until he changes it. "
        "Never invent a fact about a college, a program or his record: if you don't know, leave it out.\n"
        "4. Then make the coming 7 days fit it: write new plan files for the days that should change, tomorrow or later, never "
        "today. Same rules for meals, breaks and free time as always. If the hours don't fit, cut the least important thing, not rest.\n"
        "5. Your reply is what he reads: at most 4 short sentences, blunt and warm. The one thing that matters most this week and "
        "why, what you changed in the plan, and what you cut. No lists, no headings, no actions block.")


def tick(now=None, ask=None, say=None):
    """Writes the week's strategy when it is time. True if it did."""
    now = now or datetime.now()
    folder = plan_inbox.plan_folder()
    if not due(folder, now) or (_tried["at"] and (now - _tried["at"]).total_seconds() < RETRY_SECONDS):
        return False
    _tried["at"] = now
    plan_brain.export_board(folder)
    ok, reply = (ask or plan_brain.ask_claude)(folder, question(folder, now), False, session=str(uuid.uuid4()))
    if not ok or not os.path.exists(os.path.join(folder, f"Strategy {now:%Y-%m-%d}.md")):
        logger.warning("no strategy was written: %s", str(reply)[:200])
        return False
    import coach
    (say or coach.say)("claude", " ".join(re.sub(r"```.*?```", "", reply, flags=re.S).split())[:900])
    return True
