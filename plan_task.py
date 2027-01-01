"""Which daily task a planned block counts toward, so working through the plan fills the goals in Tasks.

A block that names a task is that task's ("USACO review: Hoofball" is usaco, "Chinese Anki" is Chinese). Schoolwork
goes to the task called School. Anything else (TypeSense, ExploraVision, COSMOS) counts toward no daily goal."""
import re

_SCHOOL_TASK = re.compile(r"\b(school|homework|hw)\b", re.I)
_SCHOOL_WORK = re.compile(
    r"\b(school|homework|hw|physics|calc|calculus|math|precalc|english|essay|romeo|juliet|r&j|history|biology|chemistry|"
    r"spanish|csp|ens|canvas|quiz|exam|midterm|finals?|worksheet|packet|today's misses)\b", re.I)
_SCHOOL_SITES = ("instructure.com", "collegeboard.org", "webassign.net", "pearson.com")
_NOT_SCHOOL = re.compile(r"\b(typesense|exploravision|cosmos|carmen|gsdsef)\b", re.I)


def match(title, tasks, sites=()):
    """The id of the task `title` counts toward, or None."""
    import plan_inbox
    title = plan_inbox.plain_title(title)
    live = [t for t in tasks if t.get("name") and not t.get("archived") and not t.get("isDeleted")]
    named = [t for t in live if re.search(rf"\b{re.escape(t['name'].strip())}\b", title, re.I)]
    if named:
        return max(named, key=lambda t: len(t["name"]))["id"]
    if _NOT_SCHOOL.search(title):
        return None
    if _SCHOOL_WORK.search(title) or any(str(s).lower().endswith(_SCHOOL_SITES) for s in sites):
        return next((t["id"] for t in live if _SCHOOL_TASK.search(t["name"])), None)
    return None


def rules(task_id):
    """The task's own blocking, as start_session takes it, or None: no such task, or nothing was ever picked for it."""
    import tasks_store
    task = tasks_store.get_task(task_id) if task_id else None
    if not task or not (task.get("processBlocklist") or task.get("domainWhitelist") or task.get("browserProfileBlocklist")):
        return None
    return {"apps": list(task.get("processBlocklist") or []), "sites": list(task.get("domainWhitelist") or []),
            "profiles": list(task.get("browserProfileBlocklist") or []), "name": task.get("name") or ""}


def for_block(block):
    import tasks_store
    return match(block["title"], tasks_store.load_tasks(), block.get("sites", ()))
