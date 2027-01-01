"""The rest of Carmen, for Claude: reading it and changing it. plan_actions.py passes on what it has no action for.

Reads come back to Claude (see hands.finish), so it can answer from them. One rule runs through the block and allow
lists: while a session is running these only tighten. Letting something in stays with allow_site and allow_app, which
need a reason and are logged. Sign-ins, tokens and a guide's or family's rules are not reachable from here."""
import json
import re
from datetime import date, datetime, timedelta

READS = ("read_lists", "read_data", "mixer", "reminders")      # the last two are done by plan_actions
MOST = 4000                      # characters of one read: it goes into a conversation

HELP = (
    "READ before you answer about his things: read_lists, read_data(what: tasks, board, notes, sessions, history, screentime, "
    "review, events, requests, settings, breaks, score). What they return comes back to you.\n"
    "LISTS: apps are BLOCKED apps, sites are ALLOWED sites (blocking a site means removing it from the allowed ones). "
    "change_list(list 'apps' or 'sites', where 'default', 'session', 'task:<name>', add [..], remove [..]), "
    "save_group(name, apps [..]), delete_group(name). While a session runs lists only get stricter; use allow_site or allow_app "
    "to let something in.\n"
    "ALSO: pomodoro(focus, break, cycles, lock), switch_session, end_waiting_session(name), set_task(name, to, recurrence, "
    "archived), cash_in(name, minutes), add_topic(name), add_problem(topic, subject, name, stars, notes), "
    "set_aside(name, out true/false), delete_problem(name), log_review(name, minutes, solved true/false, unsure 1-5 when he says how unsure he is: 1 is sure), "
    "delete_event(title), edit_event(title, start, end), answer_request(name, accept), "
    "voice(speak, listen, answer_without_name, speed, voice), other_apps(on false).")


def _lines(rows):
    return "\n".join(rows)[:MOST] or "nothing"


# --- reading ---

def _lists():
    import config
    import session_manager
    import tasks_store
    from qt_ui import app_groups
    cfg, status = config.load_config(), session_manager.get_status()
    out = [f"default blocked apps: {', '.join(cfg.get('processBlocklist') or []) or 'none'}",
           f"default allowed sites: {', '.join(cfg.get('domainWhitelist') or []) or 'none'}"]
    if status.get("isActive"):
        out += [f"running session ({status.get('eventTitle') or 'focus'}) blocked apps: {', '.join(status.get('processBlocklist') or []) or 'none'}",
                f"running session allowed sites: {', '.join(status.get('domainWhitelist') or []) or 'none'}"]
    out += [f"app group {name}: {', '.join(apps)}" for name, apps in app_groups.saved_groups().items()]
    for task in tasks_store.load_tasks():
        if task.get("processBlocklist") or task.get("domainWhitelist"):
            out.append(f"task {task['name']} blocked apps: {', '.join(task.get('processBlocklist') or []) or 'none'}; "
                       f"allowed sites: {', '.join(task.get('domainWhitelist') or []) or 'none'}")
    return _lines(out)


def _problems():
    import review_store
    return [{**p, "topic": t["name"]} for t in review_store.list_topics()
            for p in review_store.list_problems(t["id"], due_only=False)]


def _read(what):
    import ai_data
    import breaks
    import config
    import quicknote_store
    import session_manager
    what = str(what).lower()
    if what == "review":
        today = date.today().isoformat()
        rows = sorted(_problems(), key=lambda p: str(p.get("next_review_date") or "9999"))
        return _lines([f"{p['name']} ({p['topic']}, {p.get('stars', 0)} stars) next {p.get('next_review_date')}"
                       + (" DUE" if str(p.get("next_review_date") or "9999") <= today else "")
                       + (" set aside" if p.get("out_of_rotation") else "") for p in rows])
    if what == "notes":
        return _lines([i for i in quicknote_store.load()[0] if i.strip()])
    if what == "events":
        import calendar_store
        now = datetime.now().isoformat()
        rows = [e for e in calendar_store.list_events() if str(e.get("end", "")) >= now or e.get("rrule")]
        return _lines([f"{e['title']}: {e.get('start')} to {e.get('end')}" for e in sorted(rows, key=lambda e: str(e.get("start")))])
    if what == "requests":
        import schedule_inbox
        return _lines([f"{schedule_inbox.title(e)}: {e.get('date')} {e.get('start')}, {e.get('minutes')} min, {state}"
                       for state, rows in (("waiting for him", schedule_inbox.waiting()), ("accepted", schedule_inbox.answered("accepted")))
                       for e in rows])
    if what == "settings":
        import hands
        import voice
        cfg, said = config.load_config(), voice.settings()
        return _lines([f"theme {(cfg.get('theme') or {}).get('name', 'Dusk')}",
                       f"may use other apps: {hands.allowed()}", *(f"voice {k}: {v}" for k, v in said.items()),
                       f"voices to choose: {', '.join(voice.VOICES)}"])
    if what == "breaks":
        return json.dumps(breaks.all_breaks(), default=str)[:MOST]
    if what == "sessions":
        status = session_manager.get_status()
        keep = ("isActive", "isPaused", "isBreak", "lockMode", "eventTitle", "secondsRemaining", "violationCount", "startTime")
        waiting = [p.get("eventTitle") or p.get("reviewProblemName") or "focus" for p in status.get("parkedSessions") or []]
        return json.dumps({**{k: status.get(k) for k in keep}, "waiting": waiting}, default=str)
    if what in ("tasks", "board", "history", "screentime", "score"):
        if what == "history":
            import session_history
            return _lines([f"{str(e.get('startTime', ''))[:16]} to {str(e.get('endTime', ''))[11:16]} "
                           f"{e.get('eventTitle') or e.get('reviewProblemName') or 'focus'}, {e.get('violationCount', 0)} violations"
                           for e in session_history.load_all()[-40:]])
        reader = {"tasks": ai_data.tasks, "board": ai_data.board, "screentime": ai_data.screen_time, "score": ai_data.score}
        return json.dumps(reader[what](), default=str)[:MOST]
    raise ValueError(f"there is nothing called {what} to read")


# --- the lists ---

def _app_name(wanted, known):
    """The process name Carmen stores for what he called it."""
    import process_aliases
    wanted = str(wanted).strip()
    for name in known:
        if process_aliases.same_process(name, wanted):
            return name
    if wanted.lower().endswith(".exe"):
        return wanted
    import installed_apps
    plain = re.sub(r"[^a-z0-9]", "", wanted.lower())
    near = {}
    for app in installed_apps.list_installed_apps():
        process, display = app["process_name"], app.get("display_name") or app["process_name"]
        label = re.sub(r"[^a-z0-9]", "", display.lower())
        if label == plain or process_aliases.same_process(process, wanted):
            return process
        if plain and plain in label:
            near[process] = display
    if len(near) == 1:
        return next(iter(near))
    raise ValueError(f"which app is {wanted}? " + (", ".join(near.values()) if near else "none installed is called that"))


def _site(text):
    domain = re.sub(r"^(https?://)?(www\.)?", "", str(text).strip().lower()).split("/")[0]
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", domain):
        raise ValueError(f"{text} is not a site")
    return domain


def _running():
    import session_manager
    status = session_manager.get_status()
    return status if status.get("isActive") else None


def _no_loosening():
    status = _running()
    if status and not status.get("isPaused") and not status.get("isBreak"):
        raise ValueError("a session is running, so lists only get stricter. Use allow_site or allow_app with his reason, "
                         "or change this after")


def _everything_known():
    import config
    import session_manager
    from qt_ui import app_groups
    known = list(config.load_config().get("processBlocklist") or [])
    known += list(session_manager.get_status().get("processBlocklist") or [])
    return known + [a for apps in app_groups.saved_groups().values() for a in apps]


def _changed(old, add, remove, kind):
    """(new list, added, removed). Names are matched however he said them."""
    import process_aliases
    same = process_aliases.same_process if kind == "apps" else (lambda a, b: a.lower() == b.lower())
    clean = (lambda n: _app_name(n, old + _everything_known())) if kind == "apps" else _site
    removed = []
    for name in remove:
        name = clean(name)
        hits = [o for o in old if same(o, name)]
        if not hits:
            raise ValueError(f"{name} isn't on that list")
        removed += hits
    new = [o for o in old if o not in removed]
    added = []
    for name in map(clean, add):
        if not any(same(n, name) for n in new):
            new.append(name)
            added.append(name)
    return new, added, removed


def _change_list(a):
    import config
    import session_manager
    import tasks_store
    kind, where = str(a.get("list", "")).lower(), str(a.get("where") or "default")
    if kind not in ("apps", "sites"):
        raise ValueError("list is apps (blocked) or sites (allowed)")
    add, remove = list(a.get("add") or []), list(a.get("remove") or [])
    if not add and not remove:
        raise ValueError("nothing to add or remove")
    loosens = bool(remove if kind == "apps" else add)
    key = "processBlocklist" if kind == "apps" else "domainWhitelist"
    if where == "session":
        status = _running()
        if not status:
            raise ValueError("no session is running")
        if status.get("guide"):
            raise ValueError("someone else set this session, so only they can change it")
        if loosens:
            raise ValueError("to let something into a running session use allow_site or allow_app with his reason")
        new, added, removed = _changed(list(status.get(key) or []), add, remove, kind)
        lists = {"processBlocklist": status.get("processBlocklist") or [], "domainWhitelist": status.get("domainWhitelist") or [], key: new}
        session_manager.update_blocklist(lists["processBlocklist"], lists["domainWhitelist"])
        label = "the running session"
    else:
        if loosens:
            _no_loosening()
        if where == "default":
            new, added, removed = _changed(list(config.load_config().get(key) or []), add, remove, kind)
            if kind == "sites":
                config.set_focus_rules(new)                # also tells the browser extension
            else:
                config.update_config(lambda cfg: cfg.update({key: new}))
            label = "the default list"
        elif where.startswith("task:"):
            from plan_actions import _find
            task = _find(tasks_store.load_tasks(), where[5:])
            new, added, removed = _changed(list(task.get(key) or []), add, remove, kind)
            tasks_store.update_task(task["id"], {key: new})
            label = f"the task {task['name']}"
        else:
            raise ValueError("where is default, session or task:<name>")
    noun = "blocked apps" if kind == "apps" else "allowed sites"
    said = [f"added {', '.join(added)}"] if added else []
    said += [f"removed {', '.join(removed)}"] if removed else []
    return f"{noun.capitalize()} of {label}: " + ("; ".join(said) or "no change")


# --- everything else ---

def _problem(name):
    from plan_actions import _find
    return _find(_problems(), name)


def _event(title):
    import calendar_store
    from plan_actions import _find
    return _find([{**e, "name": e["title"]} for e in calendar_store.list_events()], title)


def run(a, confirm):
    """One action, as a line saying what happened. None if it isn't one of these."""
    import config
    import session_manager
    import tasks_store
    do = a.get("do")
    if do == "read_lists":
        return "His lists:\n" + _lists()
    if do == "read_data":
        return f"{a.get('what')}:\n" + _read(a.get("what"))
    if do == "change_list":
        return _change_list(a)
    if do in ("save_group", "delete_group"):
        from qt_ui import app_groups
        name, groups = str(a["name"]).strip()[:60], app_groups.saved_groups()
        if do == "delete_group":
            name = next((g for g in groups if g.lower() == name.lower()), None)
            if name is None:
                raise ValueError("there is no group called that")
            if not confirm(f"Delete the app group \"{name}\"?"):
                return f"Kept the group {name}"
            app_groups.delete_group(name)
            return f"Deleted the group {name}"
        apps = [_app_name(n, _everything_known()) for n in a.get("apps") or []]
        if not name or not apps or name in app_groups.BUILT_IN:
            raise ValueError("a group needs its own name and some apps")
        app_groups.save_group(name, apps)
        return f"Group {name}: {', '.join(apps)}"
    if do == "pomodoro":
        if _running():
            raise ValueError("a session is already running")
        cfg = config.load_config()
        session_manager.start_pomodoro_session(
            int(a.get("focus", 25)), int(a.get("break", 5)), int(a.get("cycles", 4)), "hard" if a.get("lock") == "hard" else "soft",
            list(cfg.get("processBlocklist") or []), list(cfg.get("domainWhitelist") or []))
        return "Started a pomodoro"
    if do == "switch_session":
        before = session_manager.get_status().get("parkedSessions")
        if not before:
            raise ValueError("no session is waiting")
        status = session_manager.swap_with_parked()
        return f"Switched to {(status or {}).get('eventTitle') or 'the waiting session'}"
    if do == "end_waiting_session":
        waiting = session_manager.get_status().get("parkedSessions") or []
        wanted = str(a.get("name") or "").lower()
        hits = [p for p in waiting if wanted in str(p.get("eventTitle") or p.get("reviewProblemName") or "focus").lower()]
        if len(hits) != 1:
            raise ValueError("no single waiting session matches that")
        if not confirm("End the waiting session?"):
            return "Kept the waiting session"
        session_manager.end_parked_session(hits[0].get("parkId"))
        return "Ended the waiting session"
    if do in ("set_task", "cash_in"):
        from plan_actions import _find
        task = _find(tasks_store.load_tasks(), a["name"])
        if do == "cash_in":
            import session_history
            tasks_store.cash_in(task["id"], date.today(), int(a["minutes"]), session_history.load_all())
            return f"Cashed in {int(a['minutes'])} minutes on {task['name']}"
        change = {}
        if a.get("to"):
            change["name"] = str(a["to"]).strip()[:200]
        if a.get("recurrence"):
            if a["recurrence"] not in ("daily", "weekly_days", "weekly_total", "biweekly_total", "monthly_total"):
                raise ValueError("that is not a way a task can repeat")
            change["recurrence"] = a["recurrence"]
        if a.get("archived") is not None:
            change["archived"] = bool(a["archived"])
        if not change:
            raise ValueError("nothing to change")
        tasks_store.update_task(task["id"], change)
        return f"Changed {task['name']}"
    if do == "add_topic":
        import review_store
        if not review_store.create_topic(str(a["name"]).strip()[:100]):
            raise ValueError("could not make the topic")
        return f"Added the topic {a['name']}"
    if do == "add_problem":
        import review_store
        from plan_actions import _find
        topic = _find(review_store.list_topics(), a["topic"])
        subject = _find(review_store.list_subjects(topic["id"]), a["subject"])
        made = review_store.create_problem(topic["id"], subject["id"], str(a["name"]).strip()[:200],
                                           max(1, min(5, int(a.get("stars", 3)))), "text", description_text=str(a.get("notes") or ""))
        if not made:
            raise ValueError("could not add the problem")
        return f"Added {a['name']} to review"
    if do in ("set_aside", "delete_problem", "log_review"):
        import review_store
        problem = _problem(a["name"])
        if do == "set_aside":
            review_store.set_out_of_rotation(problem["id"], bool(a.get("out", True)))
            return f"{problem['name']} is {'set aside' if a.get('out', True) else 'back in review'}"
        if do == "delete_problem":
            if not confirm(f"Delete the review problem \"{problem['name']}\"?"):
                return f"Kept {problem['name']}"
            review_store.delete_problem(problem["id"])
            return f"Deleted {problem['name']}"
        minutes, solved = int(a["minutes"]), a.get("solved")
        if solved is None or not 0 < minutes <= 600:
            raise ValueError("it needs the minutes and whether he solved it alone")
        # it moves the schedule and the score, so he sees exactly what is about to be logged
        unsure = max(1, min(5, int(a.get("unsure") or 3)))
        said = f", uncertainty {unsure}" if a.get("unsure") else ""
        if not confirm(f"Log {problem['name']}: {minutes} minutes, {'solved alone' if solved else 'needed help'}{said}?"):
            return f"Kept {problem['name']} as it was"
        review_store.finish_review_for_problem(problem["id"], minutes * 60, self_solved=bool(solved), shakiness=unsure)
        return f"Logged {problem['name']}{said}"
    if do in ("delete_event", "edit_event"):
        import calendar_store
        event = _event(a["title"])
        if do == "delete_event":
            if not confirm(f"Delete the event \"{event['title']}\"?"):
                return f"Kept {event['title']}"
            calendar_store.soft_delete_event(event["id"])
            return f"Deleted {event['title']}"
        start = datetime.fromisoformat(str(a.get("start") or event["start"]))
        length = datetime.fromisoformat(event["end"]) - datetime.fromisoformat(event["start"])
        end = datetime.fromisoformat(str(a["end"])) if a.get("end") else start + (length if length > timedelta() else timedelta(hours=1))
        changed = {k: v for k, v in event.items() if k != "name"}
        if end <= start or not calendar_store.save_event({**changed, "start": start.isoformat(), "end": end.isoformat()}):
            raise ValueError("could not save the event")
        return f"{event['title']} is now {start:%a %H:%M} to {end:%H:%M}"
    if do == "answer_request":
        import schedule_inbox
        from plan_actions import _find
        entry = _find([{**e, "name": schedule_inbox.title(e)} for e in schedule_inbox.waiting()], a["name"])
        yes = bool(a.get("accept"))
        if not confirm(f"{'Accept' if yes else 'Decline'} \"{entry['name']}\"? {schedule_inbox.who(entry)} gets told."):
            return f"Left {entry['name']} waiting"
        schedule_inbox.answer(entry["id"], yes)
        return f"{'Accepted' if yes else 'Declined'} {entry['name']}"
    if do == "voice":
        import voice
        switches = {ours: bool(a[theirs]) for theirs, ours in
                    (("speak", "speak"), ("listen", "listen"), ("answer_without_name", "guess")) if a.get(theirs) is not None}
        if switches.get("guess") and not voice.knows_him():
            raise ValueError("teach it his voice first")
        if switches:
            voice.change(**switches)
        if a.get("speed") is not None:
            voice.set_speed(float(a["speed"]))
        if a.get("voice"):
            name = next((v for v in voice.VOICES if v.lower().startswith(str(a["voice"]).lower())), None)
            if name is None:
                raise ValueError(f"the voices are {', '.join(voice.VOICES)}")
            voice.set_voice(name)
        return "Changed the voice settings"
    if do == "other_apps":
        import hands
        if a.get("on"):
            raise ValueError("only he can switch that on, in the Carmen tab")
        hands.allow(False)
        return "Stopped using other apps"
    return None
