"""Opens a fresh Claude chat that teaches a planned block, sends it, and books the next session
when the lesson note in the brain asks for one."""
import logging
import os
import re
import sys
import threading
import time
import webbrowser
from urllib.parse import quote

MAX_TOPIC = 600
_LESSON = re.compile(r"\b(teach|learn|lesson)\b", re.I)
_NEXT = re.compile(r"^\W*another session\W*yes\D+(\d{1,3})\s*min", re.I | re.M)
_BROWSERS = ("chrome", "edge", "firefox", "brave", "opera")
FOLLOW_UP_STATE = "lesson_followups.json"
OPENED_STATE = "lessons_opened.json"

logger = logging.getLogger(__name__)


def is_lesson(block):
    """A block he is to be taught in: the plan says so, or its title or to-do reads like a lesson."""
    title, todo = str(block.get("title", "")), str(block.get("todo", ""))
    name = title.lower()
    if name.startswith("physics") and "packet" not in name:     # physics is taught; the packet is his to do
        return True
    return name.startswith(("learn", "teach")) or bool(_LESSON.search(f"{title} {todo}"))


def prompt(topic, until=None):
    stop = (f"We have until {until:%H:%M} today. Check the time as we go; 5 minutes before, stop and wrap up.\n"
            if until else "")
    return (
        "You are my teacher for this session: " + " ".join(str(topic).split())[:MAX_TOPIC] + "\n" + stop +
        "1. Before saying anything to me, read my Obsidian brain: the Google Drive folder named Lucas "
        "(lucastangsd@gmail.com), newer notes win, including earlier Lesson notes and the test announcement. "
        "Read my Canvas announcements too if you can. Never ask me what you can look up.\n"
        "2. Find what I know: a short diagnostic, one question at a time. Skip what I already have.\n"
        "3. Teach the gaps one small chunk at a time in plain English, with a worked example, then make me do one "
        "alone and wait. Do not give the answer until I try. Bring missed ideas back later.\n"
        "4. Make multiple choice and free response questions matching the announced test's format and topics.\n"
        "5. At the end (time up, or I say stop) save a note to that folder as a plain .md file named "
        "'Lesson YYYY-MM-DD HHMM.md': what we covered, what I got wrong, what is left, and one last line that is "
        "exactly 'Another session: yes, N min' or 'Another session: no'.\n"
        "Start now.")


def url(topic, until=None):
    return "https://claude.ai/new?q=" + quote(prompt(topic, until))


def _front_title():
    import ctypes
    user32 = ctypes.windll.user32
    text = ctypes.create_unicode_buffer(300)
    user32.GetWindowTextW(user32.GetForegroundWindow(), text, 300)
    return text.value


def _enter():
    import ctypes
    for flags in (0, 2):
        ctypes.windll.user32.keybd_event(0x0D, 0, flags, 0)


def send_when_ready(front_title=_front_title, enter=_enter, sleep=time.sleep):
    """claude.ai only fills the message in. Presses Enter once, and only while a Claude tab in a browser is in
    front, so the key can never land anywhere else."""
    def ready():
        title = front_title().lower()
        return "claude" in title and any(b in title for b in _BROWSERS)

    for _ in range(30):
        sleep(1)
        if ready():
            sleep(7)            # the title appears before the text is filled in
            if ready():
                enter()
                return True
    return False


def open_chat(topic, until=None, open_url=webbrowser.open):
    open_url(url(topic, until))
    if sys.platform == "win32" and open_url is webbrowser.open:
        threading.Thread(target=send_when_ready, daemon=True).start()


def open_for_running(status, blocks, now, state_path=None, open_=None):
    """Opens the lesson for the planned block being worked on, once. Covers a block that started before Carmen
    could open one (an update or relaunch), as well as a fresh start."""
    import json
    import paths
    if not (status.get("isActive") and not status.get("isPaused") and status.get("source") == "plan"):
        return False
    block = next((b for b in blocks if b["title"] == status.get("eventTitle") and b["start"] <= now < b["end"]), None)
    if not block or not is_lesson(block):
        return False
    key = f"{now:%Y-%m-%d} {block['id']}@{block['start']:%H:%M}"
    state_path = state_path or paths.private_path(OPENED_STATE)
    try:
        with open(state_path, encoding="utf-8") as f:
            opened = json.load(f)
    except (OSError, ValueError):
        opened = []
    if key in opened:
        return False
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump((opened + [key])[-100:], f)
    (open_ or open_chat)(f"{block['title']}. {block.get('todo', '')}", until=block["end"])
    return True


def follow_ups(folder, now, state_path=None):
    """(note name, minutes) for today's lesson notes that ask for another session and have not been booked."""
    import json
    import paths
    state_path = state_path or paths.private_path(FOLLOW_UP_STATE)
    try:
        with open(state_path, encoding="utf-8") as f:
            booked = json.load(f)
    except (OSError, ValueError):
        booked = []
    found = []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    for name in sorted(names):
        if name in booked or not (name.startswith(f"Lesson {now:%Y-%m-%d}") and name.endswith(".md")):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                match = _NEXT.search(f.read(100_000).replace("\\", ""))
        except (OSError, UnicodeError):
            continue
        if match:
            found.append((name, max(10, min(90, int(match[1])))))
    return found


def mark_booked(name, state_path=None):
    import json
    import paths
    state_path = state_path or paths.private_path(FOLLOW_UP_STATE)
    try:
        with open(state_path, encoding="utf-8") as f:
            booked = json.load(f)
    except (OSError, ValueError):
        booked = []
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump((booked + [name])[-200:], f)


def book_follow_ups(folder, now, blocks, notify=None):
    """Puts each asked-for session in today's next free gap. `blocks` is today's plan."""
    import pause_judge
    import plan_brain
    for name, minutes in follow_ups(folder, now):
        done = [b for b in blocks if is_lesson(b) and b["start"] <= now]
        source = max(done, key=lambda b: b["start"])["title"] if done else "Lesson"
        new = pause_judge.add_makeup(blocks, source, minutes, now)
        if new:
            for b in new[len(blocks):]:
                b["id"], b["title"] = f"lesson-{b['start']:%H%M}", f"Learn more: {source}"[:80]
            plan_brain.save_plan(folder, new, now)
            blocks = new
            said = f"{minutes} more minutes booked at {new[-1]['start']:%H:%M}."
        else:
            said = f"You need {minutes} more minutes, but today is full. Plan it tomorrow."
        mark_booked(name)
        if notify:
            notify("Another lesson", said)
