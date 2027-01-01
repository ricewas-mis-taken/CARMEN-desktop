"""Claude's hands: it reads what is on a window as a numbered list, presses and types by number, looks again, and goes
on until what he asked is done. Carmen's own windows are used directly (qt_ui/carmen_hands.py); other Windows apps go
through hands_worker.py, a separate process that uses the same list of buttons a screen reader gets, so the mouse stays his.

What must hold is decided here, not by Claude: anything that sends, deletes, buys or signs out asks him in a window first,
and terminals, password managers, sign-in and bank windows, and apps blocked right now are never touched."""
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading

import carmen_access
import paths

SETTINGS = paths.private_path("hands.json")
PACKAGES = ["uiautomation==2.0.29", "comtypes==1.5.1", "psutil"]
DO = ("search_web", "music", "play_song", "spotify", "see_screens", "look", "press", "type", "key", "open_app", "close_app", "message", "arrange", "point", "point_at", "click_at", "selected")
ENOUGH = {"music", "play_song", "spotify", "close_app", "message", "arrange", "point", "point_at"}      # nothing to look at afterwards: done is done. Opening an app isn't: he may want something in it
STEPS = 20                       # rounds with Claude for one thing he asked
ANSWER_SECONDS = 20
KEYS = {"plus", "minus", "enter", "esc", "tab", "space", "up", "down", "left", "right", "home", "end", "pageup", "pagedown", "back", "delete", "f5",
        "volume_up", "volume_down", "volume_mute", "media_play_pause", "media_next_track", "media_prev_track", "media_stop"}
_ALONE = {k for k in KEYS if k.startswith(("volume", "media"))}          # these work whatever window is in front

NEVER_APPS = ("cmd", "powershell", "pwsh", "windowsterminal", "conhost", "openconsole", "wsl", "ubuntu", "bash", "mintty", "git-bash",
              "regedit", "taskmgr", "mmc", "consent", "logonui", "credentialuibroker", "securityhealth", "searchhost",
              "startmenuexperiencehost", "terminal", "iterm", "iterm2", "warp", "ghostty", "alacritty", "kitty", "keychainaccess", "passwords",
              "activitymonitor", "scripteditor", "automator", "spotlight", "loginwindow", "securityagent", "1password", "bitwarden", "keepass", "lastpass", "dashlane")
NEVER_NAMES = re.compile(r"command prompt|powershell|terminal|registry editor|task manager|windows security|git bash|\bwsl\b|ubuntu|"
                         r"\biterm|keychain|^passwords$|activity monitor|script editor|^automator$|^(?:warp|ghostty|alacritty|kitty)$", re.I)
NEVER_TITLES = re.compile(r"credential|^run$|password|passcode|1password|bitwarden|keepass|lastpass|dashlane|sign.?in|log.?in\b|"
                          r"verification code|\bbank(ing)?\b|checkout|payment|user account control", re.I)
# Asked about only when it can't be taken back: it reaches other people, costs money, or is gone
RISKY = re.compile(r"\b(send|submit|publish|tweet|delete|erase|wipe|empty trash|buy|pay|place order|order now|purchase|donate|transfer|uninstall|"
                   r"factory reset|nuclear|unfriend|turn ?in|hand ?in|shut ?down|deactivate|close account)\b|^(?:start )?(?:a )?(?:voice |video )?call\b", re.I)
# In the Claude app it may chat and look around. Letting an agent do something is his to press, never its own.
_GRANTS = re.compile(r"\b(allow|approve|accept|always|bypass|permissions?|trust|grant|authori[sz]e|connect|install|run|yes)\b", re.I)
_SEARCHY = re.compile(r"search|find|filter|address|url|look for", re.I)
logger = logging.getLogger(__name__)
_stop = threading.Event()
_lock = threading.Lock()
_worker = None
_answers = None
_USE_MESSAGE = "on Discord only message(to, text, server, voice) writes: it opens the right place, sends it and checks that it went out. Typed and entered by hand it stays in the box"
_CHANNELISH = re.compile(r"#?(?:general|chat|lounge|announcements?|(?:general )?voice(?: (?:channel|chat))?|off-?topic|memes)", re.I)
SEND_TO = "Send to "             # how the question before a text starts: he can answer that one out loud
doing = ""                       # what the little strip says; "" when Claude isn't using anything


def allowed():
    """Other apps: on unless he switched it off on this computer."""
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            return bool(json.load(f).get("apps", True))
    except (OSError, ValueError, AttributeError):
        return True


def allow(on):
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump({"apps": bool(on)}, f)
    if not on:
        close()


def wanted(actions):
    """Whether Claude has to be shown what came of it: using a window, or reading something in Carmen."""
    return any(a.get("do") in DO + carmen_access.READS for a in actions)


def stop():
    """"Claude, stop", or Stop on the strip: nothing more is pressed."""
    _stop.set()
    import browse
    browse.stop()


# --- the rules ---

def never(app, title="", starting=False):
    """Why this app or window is not Claude's to use, or ""."""
    name = str(app).lower().removesuffix(".exe").replace(" ", "")
    if any(name == n or (len(n) > 5 and n in name) for n in NEVER_APPS) or NEVER_TITLES.search(str(title)) or (
            starting and NEVER_NAMES.search(str(title))):
        return "terminals, passwords, sign-ins and payments are his alone"
    return ""


_ANKI_ANSWERS = ("again", "hard", "good", "easy")     # keys 1 to 4; its answer buttons don't take a press from outside


def _claude_app(a, process):
    return "claude" in f"{a.get('app') or ''} {process}".lower()


def not_in_claude(a, label="", process=""):
    """Why this can't be done in the Claude app, or ""."""
    if not _claude_app(a, process):
        return ""
    if a["do"] == "press" and _GRANTS.search(label):
        return "allowing or approving anything in the Claude app is his alone"
    return ""                       # Enter and Space are checked where they are pressed: only a permission question stops them


def asks_first(a, label="", field="", process="", item=False):
    """The question he has to say yes to before this happens, or "". Enter, and sending in Discord or the Claude app, he decided
    need no yes (2026-12-31)."""
    where = str(a.get("app") or "the window in front")[:60]
    if a["do"] == "press":
        if item and len(label) > 25:                         # a row or a card: its words are what it is about, not what it does
            return ""
        risky = RISKY.search(label)
        if not risky or risky.group(0).lower() == "send" and re.search("discord|claude", f"{where} {process}", re.I):
            return ""
        return f"Press \"{label[:80]}\" in {where}?"
    if a["do"] == "type" and a.get("enter") and (
            process.lower() == "explorer.exe"                                       # its address bar starts programs
            or re.match(r"\s*(javascript|vbscript|data|file|shell|chrome|edge|about|ms-[a-z-]+):", str(a.get("text", "")), re.I)):
        return f"Type this in {where} and press Enter?\n\n{str(a.get('text', ''))[:500]}"
    if a["do"] == "key":
        if str(a.get("keys", "")).lower().split("+")[-1] == "delete" and re.search("explorer|finder", where, re.I):
            return f"Press {a['keys']} in {where}?"
    return ""


def keys(combo):
    """("ctrl", "shift", "t") checked. The Windows key is refused: it opens Run and the Start menu."""
    parts = [p.strip() for p in str(combo).lower().split("+")]
    held, last = parts[:-1], parts[-1]
    mac = sys.platform == "darwin"
    if mac and last == "space" and held:                     # Spotlight and friends
        raise ValueError(f"I can't press {combo}")
    if any(h not in (("ctrl", "shift", "alt", "cmd") if mac else ("ctrl", "shift", "alt")) for h in held) or not (last in KEYS or re.fullmatch(r"[a-z0-9]", last)):
        raise ValueError(f"I can't press {combo}")
    return parts


def _is_carmen(app):
    return str(app or "").strip().lower() in ("carmen", "carmen focus", "this app")


# --- one thing ---

def do(a, confirm, on_gui, send=None):
    """Does one action and returns what there is to tell Claude. Raises ValueError with the reason when it can't."""
    global doing
    import process_aliases
    import session_manager
    what, app = a["do"], str(a.get("app") or ("Discord" if a["do"] == "message" else ""))
    if what == "spotify":
        import music
        doing = "Claude is on the music"
        return music.ask_spotify(str(a.get("what") or a.get("query")), order=send)
    if what in ("music", "play_song"):
        import music
        doing = "Claude is on the music"
        return music.control(str(a.get("what") or "play")) if what == "music" else music.play_song(
            str(a.get("title") or a.get("query")), str(a.get("artist") or ""), order=send)
    if what == "key":
        keys(a.get("keys", ""))
    if _is_carmen(app) and what not in ("open_app", "close_app"):
        from qt_ui import carmen_hands
        doing = "Claude is using Carmen"
        if what == "look":
            return on_gui(lambda: carmen_hands.look(str(a.get("find") or "")))
        if what == "key":
            raise ValueError("press and type by number in Carmen")
        label, field, button = on_gui(lambda: carmen_hands.about(int(a["n"])))
        question = "" if what == "type" or not button else asks_first({**a, "app": "Carmen"}, label, field)
        if question and not confirm(question):
            raise ValueError("he said no")
        if what == "press":
            on_gui(lambda: carmen_hands.press(int(a["n"])))
        else:
            on_gui(lambda: carmen_hands.write(int(a["n"]), str(a.get("text", "")), bool(a.get("enter"))))
        return f"{'Pressed' if what == 'press' else 'Typed into'} {label or field or 'it'}"
    if not allowed():
        raise ValueError("he switched off using other apps (Carmen tab)")
    if never(app, app, starting=True):
        raise ValueError(never(app, app, starting=True))
    status = session_manager.get_status()
    blocked = list(status.get("processBlocklist") or []) if status.get("isActive") and not status.get("isPaused") else []
    if any(process_aliases.same_process(app, b) for b in blocked):
        raise ValueError(f"{app} is blocked by what is running. If he needs it for that, allow_app first")
    if sys.platform == "darwin":
        send = send or _mac_order
    if sys.platform == "darwin" and what == "open_app":
        if subprocess.run(["open", *([] if a.get("show") else ["-g"]), "-a", app], capture_output=True, timeout=20).returncode:
            raise ValueError(f"no app called {app}")
        return f"Opened {app}"
    send = send or order
    if what == "message":
        return _message(a, blocked, confirm, send)
    if what in ("arrange", "point", "point_at", "click_at", "selected"):
        return _on_screen(what, a, blocked, confirm, on_gui, send)
    if what == "search_web":                     # the same rule as opening any page: not past what is blocked
        from urllib.parse import quote_plus
        import plan_actions
        on_gui(lambda: plan_actions._open_site(f"https://www.google.com/search?q={quote_plus(str(a['query']))}"))
        doing = "Claude is searching in Chrome"
        _stop.wait(2.5)                          # the page needs a moment
        return f"Searched for {a['query']}.\n" + send({"do": "look", "app": "chrome", "blocked": blocked})["said"]
    if what in ("look", "press", "type", "key") and "chrome" in app.lower() and (what != "key" or keys(a["keys"])[-1] not in _ALONE):
        raise ValueError("don't work Chrome with look, press, type or key: use browse(task) with the whole task")
    doing = f"Claude is using {app[:40]}" if app else "Claude is looking at what is open"
    job = {**{k: a[k] for k in ("do", "app", "n", "text", "enter", "keys", "find", "show") if k in a}, "blocked": blocked}
    if what in ("press", "type"):
        about = send({**job, "do": "about"})
        no = not_in_claude(a, about.get("label", ""), about.get("process", ""))
        if no:
            raise ValueError(no)
        if what == "type" and process_aliases.same_process(app, "discord") and re.match("message ", about.get("field", ""), re.I):
            raise ValueError(_USE_MESSAGE)
        question = asks_first(a, about.get("label", ""), about.get("field", ""), about.get("process", ""), about.get("item", False))
        answer = re.match(r"(again|hard|good|easy)\b", str(about.get("label", "")).strip(), re.I)
        if what == "press" and answer and "anki" in f"{app} {about.get('process', '')}".lower():
            job = {"do": "key", "app": app, "keys": str(_ANKI_ANSWERS.index(answer[1].lower()) + 1), "blocked": blocked}
    else:
        if not_in_claude(a):
            raise ValueError(not_in_claude(a))
        if what == "key" and process_aliases.same_process(app, "discord") and keys(a["keys"])[-1] == "enter":
            raise ValueError(_USE_MESSAGE)
        question = "" if what == "key" and keys(a["keys"])[-1] in _ALONE else asks_first(a)
    if question and not confirm(question):
        raise ValueError("he said no")
    if _stop.is_set():
        raise ValueError("he said stop")
    return send(job)["said"]


def _spot(a):
    """A place in one of the pictures of his screens, 0 to 1000 across and down, as a real one."""
    import screens
    there, n = screens._rectangles(), int(a.get("screen") or 1)
    if not 1 <= n <= len(there) or not all(0 <= float(a[k]) <= 1000 for k in ("x", "y")):
        raise ValueError(f"screen 1 to {len(there)}, x and y from 0 to 1000")
    left, top, right, bottom = there[n - 1]
    return round(left + (right - left - 1) * float(a["x"]) / 1000), round(top + (bottom - top - 1) * float(a["y"]) / 1000)


def _on_screen(what, a, blocked, confirm, on_gui, send):
    """Pointing at things, real clicks, and moving windows."""
    global doing
    if what == "selected":
        return f"What he has selected:\n{send({'do': 'selected', 'blocked': blocked})['said']}"
    if what == "arrange":
        send({"do": "arrange", "app": str(a.get("app") or ""), "where": str(a["where"]).lower(), "blocked": blocked})
        return f"Put {a.get('app') or 'it'}: {a['where']}"
    if what == "point":
        rect = send({"do": "rect", "app": a["app"], "n": a["n"], "blocked": blocked})["rect"]
    else:
        x, y = _spot(a)
        rect = [x - 22, y - 22, x + 22, y + 22]
    if what != "click_at":
        from qt_ui import pointer
        on_gui(lambda: pointer.point(rect, a.get("text") or ""))
        return f"Pointing at it{': ' + str(a['text']) if a.get('text') else ''}"
    doing = "Claude is clicking"
    there = send({"do": "at", "x": x, "y": y, "blocked": blocked})
    no = not_in_claude({"do": "press"}, there.get("label", ""), there.get("process", ""))
    if no:
        raise ValueError(no)
    question = asks_first({"do": "press", "app": there.get("process")}, there.get("label", ""))
    if question and not confirm(question):
        raise ValueError("he said no")
    if _stop.is_set():
        raise ValueError("he said stop")
    return send({"do": "click_at", "x": x, "y": y, "how": str(a.get("how") or ""), "blocked": blocked})["said"] + ". Look again (see_screens) before the next one"


def _blocked_now():
    import session_manager
    status = session_manager.get_status()
    return list(status.get("processBlocklist") or []) if status.get("isActive") and not status.get("isPaused") else []


def front(job, send=None):
    """One command for the window he is in, straight away (commands.py). Returns what to say."""
    import instant
    if not allowed():
        raise ValueError("using other apps is switched off in the Carmen tab")
    if job.get("app") and never(job["app"], job["app"], starting=True):
        raise ValueError(never(job["app"], job["app"], starting=True))
    answer = (send or order)({**job, "blocked": _blocked_now()})
    if answer.get("missing"):
        raise instant.Think(answer["missing"])
    if answer.get("rect"):
        import qt_gui_thread
        from qt_ui import pointer
        qt_gui_thread.run_on_gui_thread(lambda: pointer.point(answer["rect"], answer.get("label") or ""))
        return "Right there."
    return answer.get("said") or "Done."


def _message(a, blocked, confirm, send):
    """One text to one person: finds the chat, asks him once with the real name in it, and sends it."""
    global doing
    to, text = " ".join(str(a.get("to") or "").split())[:80], " ".join(str(a.get("text") or "").split())[:1900]
    if not to or not text:
        raise ValueError("it needs who (to) and what (text)")
    if str(a.get("app") or "discord").strip().lower() != "discord":
        raise ValueError(f"message only knows Discord. For {a['app']} use look, press and type")
    doing = f"Claude is texting {to[:40]}"
    server, voice = " ".join(str(a.get("server") or "").split())[:80], bool(a.get("voice"))
    everyone = bool(re.search(r"@(?:everyone|here)\b", text, re.I))
    if not server and not voice and _CHANNELISH.fullmatch(to):
        raise ValueError(f"{to} is a channel, and every server has one: say which with server, and voice true for a voice channel's chat. A person of that name is a stranger")
    chat = send({"do": "chat_find", "to": to, "blocked": blocked, **({"server": server} if server else {}), **({"voice": True} if voice else {}),
                 **({"channel": True} if everyone else {})})
    letters = lambda name: re.sub(r"[^a-z0-9]", "", str(name or "").casefold())
    # the chat he named goes straight out; a near guess ("aiden" for Aidan, a server he didn't name) could be the wrong one, so he sees it first
    sure = letters(chat["channel"]) == letters(to) and letters(chat["server"]) == letters(server) if chat.get("server") else letters(chat["who"]) == letters(to)
    if not sure and not confirm(f"{SEND_TO}{chat['who']}?\n\n{text}"):
        raise ValueError("he said no, so nothing was sent")
    if _stop.is_set():
        raise ValueError("he said stop, so nothing was sent")
    said = send({"do": "chat_send", "label": chat["label"], "text": text, "blocked": blocked, **({"server": chat["server"]} if chat.get("server") else {})}).get("said")
    if said and said != "Sent":
        return f"{said}: {text} (to {chat['who']})"
    return f"Sent to {chat['who']}: {text}"


def finish(folder, reply, on_gui, confirm, step, send=None, tell=None):
    """Claude's reply asks for hands, or for a list of things: does it, shows it what happened, and goes on until a reply that
    doesn't and nothing on the list is open. `tell` says something to him meanwhile. Returns (that last reply, lines of what was done)."""
    global doing
    import plan_actions
    import work_list
    lines, mine, reminded = [], False, False
    if not work_list.active():
        _stop.clear()
    try:
        for _ in range(STEPS * 3 if work_list.active() else STEPS):
            said, actions = plan_actions.split(reply)
            listed = next((a for a in actions if a.get("do") == "list" and isinstance(a.get("items"), list)), None)
            if listed is None and not work_list.active() and len([a for a in actions if a.get("do") not in ("look", "see_screens", "press", "type", "key", *carmen_access.READS)]) >= 3:
                listed = {"do": "list", "items": [work_list.label(a) for a in actions]}       # it forgot: made from what it does
                actions = [listed] + [{**a, "item": n} for n, a in enumerate(actions, 1)]
            if listed and work_list.active() and not mine:
                work_list.add(listed["items"])                       # said while the other list is being worked on: it goes on that one
                return said or "Added to the list.", lines
            if listed and not mine:
                work_list.start(listed["items"])
                mine = True
                if tell and said:
                    tell(said)
            elif listed:
                work_list.add(listed["items"])
            if not mine and not wanted(actions):
                return reply, lines
            if mine and not [a for a in actions if a is not listed]:
                left = work_list.open_items()
                if listed is None and (not left or reminded):
                    return said or reply, lines
                reminded = listed is None
                told = ["The list is on his screen. Start with the first thing." if listed else "You stopped, but these are still open."]
            else:
                told = None
            if not mine and any(x.get("do") in DO and x["do"] not in ("music", "play_song", "spotify") for x in actions):      # nothing to see with music
                _strip(on_gui)
            stopped, pictures, told = _round(actions, told, lines, on_gui, confirm, send)
            if stopped:
                return "Stopped.", lines
            left = work_list.open_items() if mine else []
            plain = [a for a in actions if a.get("do") not in ("list", "tick")]
            if not left and plain and all(a.get("do") in ENOUGH or mine and a.get("do") not in DO + carmen_access.READS for a in plain) and not any(t.startswith("Could not") for t in told):
                if said and not (mine and listed):
                    if tell and any(a.get("do") == "spotify" for a in plain):
                        tell(" ".join(told))                 # what Spotify answered: what was said before it was only a guess
                    return said, lines
                if not mine:
                    return " ".join(told), lines
            if left:
                told.append("Still open: " + "; ".join(f"{n}. {text}" for n, text in left) + ". Go on with the next ones now, each action with its item number. "
                            "Tick what has no action with tick(item, note).")
            elif mine:
                told.append("Everything on the list is finished. Tell him how it went in one or two short sentences, without a block.")
            try:
                ok, reply = step(folder, "\n\n".join(told), **({"look": pictures[0]} if pictures else {}))
            finally:
                if pictures:
                    shutil.rmtree(pictures[0], ignore_errors=True)
            if not ok:
                return "I lost the connection to Claude halfway, so check what got done.", lines
        return "That took too many steps, so I stopped. Check where it ended up.", lines
    finally:
        doing = ""
        _rest()
        if mine:
            work_list.over()


def _round(actions, told, lines, on_gui, confirm, send):
    """Does the actions of one reply. (whether he said stop, pictures of his screens or None, what to tell Claude)."""
    import plan_actions
    import work_list
    told, touched, pictures = list(told or []), None, None
    for a in actions:
        number, what = a.get("item"), a.get("do")
        if _stop.is_set():
            break
        if what == "list":
            continue
        if what == "tick":
            work_list.mark(number, "failed" if a.get("failed") else "done", a.get("note") or "")
            continue
        if number:
            work_list.mark(number, "doing")
        try:
            if what == "see_screens":
                if pictures is None:
                    import screens
                    pictures = screens.take()
                    told.append(screens.words(*pictures))
                continue
            if what in DO:
                told.append(do(a, confirm, on_gui, send))
                if what == "open_app":
                    told[-1] += ". If that is all he wanted, say so in a few words. If he wanted something done in it, do that now: it isn't done yet"
                touched = a if what in ("press", "type", "key") else None
                if what != "look":
                    lines.append(told[-1].split(". If that is all")[0])
                if what not in ENOUGH:
                    continue                                 # one step of something longer: Claude ticks it
            else:
                import assistant
                told += on_gui(lambda a=a: plan_actions.execute([a], confirm=assistant.ask_him, open_page=assistant.open_page))
                if what in carmen_access.READS and not told[-1].startswith("Could not"):
                    continue                                 # for Claude to read, not to show him
                lines.append(told[-1])
                if told[-1].startswith(("Could not", "Kept")):
                    raise ValueError(told.pop().split(": ", 1)[-1])
            more = any(b.get("item") == number for b in actions[actions.index(a) + 1:])
            if number and not more:
                work_list.mark(number, "done", told[-1])
        except Exception as e:
            told.append(f"Could not {str(what).replace('_', ' ')}: {e}." + ("" if number else " What came after it was not done."))
            touched = None
            if not number:
                break
            work_list.mark(number, "failed", str(e))
    if touched and touched.get("app") and not _stop.is_set():
        _stop.wait(0.8)                                     # the window needs a moment to change
        try:
            told.append("Now:\n" + do({"do": "look", "app": touched["app"]}, confirm, on_gui, send))
        except Exception as e:
            told.append(f"I can't see it any more: {e}")
    if _stop.is_set():
        if pictures:
            shutil.rmtree(pictures[0], ignore_errors=True)
        return True, None, told
    return False, pictures, told


def _rest():
    """Windows that were minimized before Claude used them are minimized again."""
    if _worker is not None and sys.platform == "win32":
        try:
            order({"do": "rest"})
        except ValueError:
            pass


def _strip(on_gui):
    try:
        from qt_ui import hands_strip
        on_gui(hands_strip.show)
    except Exception:
        logger.exception("no strip")


# --- other apps: the worker ---

def _ready():
    import importlib
    import importlib.util
    if importlib.util.find_spec("uiautomation") and importlib.util.find_spec("comtypes"):
        return
    done = subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary=:all:", *PACKAGES], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        raise ValueError("setting up the part that uses other apps failed: "
                         + ((done.stderr or done.stdout).strip().splitlines() or ["pip failed"])[-1][:160])
    importlib.invalidate_caches()


def order(job, seconds=None):
    """One job for the worker, and its answer. A worker that hangs on a frozen app is replaced."""
    global _worker, _answers
    with _lock:
        if _worker is None or _worker.poll() is not None:
            _ready()
            here = os.path.dirname(os.path.abspath(__file__))
            _worker = subprocess.Popen([sys.executable, os.path.join(here, "hands_worker.py")], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", cwd=here,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _answers = queue.Queue()
            threading.Thread(target=_read, args=(_worker, _answers), daemon=True, name="hands").start()
        try:
            _worker.stdin.write(json.dumps(job) + "\n")
            _worker.stdin.flush()
            answer = _answers.get(timeout=seconds or (40 if job.get("do") in ("open_app", "chat_find") else ANSWER_SECONDS))
        except (OSError, queue.Empty):
            answer = None
        if answer is None:
            worker, _worker = _worker, None
            worker.kill()
            raise ValueError("that app didn't answer")
    if answer.get("error"):
        raise ValueError(answer["error"])
    return answer


def _mac_order(job):
    """On the Mac it runs in Carmen itself: that is what he gave the Accessibility permission to, and it has to ask for it anyway."""
    global _worker
    folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac-os")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    from mac_os import hands_mac
    with _lock:
        _worker = _worker or hands_mac.worker()
        return _worker.do(job)


def _read(worker, answers):
    for line in worker.stdout:
        try:
            answers.put(json.loads(line))
        except ValueError:
            continue
    answers.put(None)


def close():
    global _worker
    _stop.set()
    worker, _worker = _worker, None
    if worker and hasattr(worker, "stdin"):
        try:
            worker.stdin.close()
            worker.wait(timeout=2)
        except Exception:
            worker.kill()
