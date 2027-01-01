"""The fast lane of sync: things that must reach the other computer within
seconds, not minutes -- finished focus sessions (so a task's logged minutes
match on every computer) and the running session itself (start, pause,
resume, end, rule changes, waiting sessions), so two computers behave as one.

Same cloud table and same rules as sync_client's slower lane (newest write
wins, enforced by the database trigger), but its own loop, its own pull
cursor, and a small query: only this lane's table names, only rows newer than
the cursor. Nothing here needs new SQL.

The loop polls every few seconds all the time while logged in -- the other
computer cannot know a session started elsewhere unless it asks. A failure
(offline, database not set up yet) backs off quietly instead of retrying
every few seconds forever.
"""
import hashlib
import json
import os
import zlib
import platform
import re
import threading
import time
from datetime import datetime, timedelta

import httpx

import auth_manager
import calendar_store
import config
import device_id
import multi_device
import plan_ml
import plan_store
import quicknote_store
import scribe_store
import sync_photos
import review_store
import screentime_store
import server_clock
import session_history
import session_manager
import sync_client
import sync_cloud
from calendar_log import logger
import paths

HISTORY_TABLE = "session_history"
LIVE_TABLE = "live_session"
LIVE_SYNC_ID = "current"          # one row per account: the state of "what is running"
REVIEW_TABLE = "live_review"      # the review being timed with no task session under it
LANE_TABLES = sync_cloud.FAST_LANE_TABLES
POLL_SECONDS = 5
MAX_BACKOFF_SECONDS = 60

_PRIVATE = paths.PRIVATE
CURSOR_PATH = os.path.join(_PRIVATE, "live_cursor.txt")
HISTORY_PUSHED_PATH = os.path.join(_PRIVATE, "live_history_pushed.txt")
LIVE_PUSHED_PATH = os.path.join(_PRIVATE, "live_state_pushed.txt")
REVIEW_PUSHED_PATH = os.path.join(_PRIVATE, "live_review_pushed.txt")
SETTINGS_TABLE = "settings"       # the saved block/allow lists and Start-dialog defaults
QUICKNOTE_TABLE = "quicknote"     # the one shared bullet-point note
QUICKNOTE_PUSHED_PATH = os.path.join(_PRIVATE, "live_quicknote_pushed.txt")
SCRIBE_TABLE = "scribe"           # the Scribe board's layers (its images go as photos)
CHAT_TABLE = "chat"             # what was said between him and Claude, one row per line
CHAT_PUSHED_PATH = os.path.join(_PRIVATE, "live_chat_pushed.txt")
PLANS_TABLE = "plans"             # one row per planned day (nightly plan), newest edit of a day wins
PLAN_EXAMPLES_TABLE = "plan_examples"   # what plan_ml was taught, merged line by line
PLANS_PUSHED_PATH = os.path.join(_PRIVATE, "live_plans_pushed.txt")
PLAN_EXAMPLES_PUSHED_PATH = os.path.join(_PRIVATE, "live_plan_examples_pushed.txt")
SCRIBE_PUSHED_PATH = os.path.join(_PRIVATE, "live_scribe_pushed.txt")
SETTINGS_PUSHED_PATH = os.path.join(_PRIVATE, "live_settings_pushed.txt")
SCREENTIME_PUSHED_PATH = os.path.join(_PRIVATE, "live_screentime_pushed.json")
SCREENTIME_TABLE = "screentime"   # one row per computer per day; each computer writes only its own
SCREENTIME_PUSH_SECONDS = 60      # it changes every second; once a minute is plenty

_NAIVE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?$")
_AWARE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")

_wake = threading.Event()
_enabled = True
# How long to wait between passes. sync_realtime replaces this with a longer wait
# while a live connection is doing the work.
_interval_provider = lambda: POLL_SECONDS


def set_interval_provider(provider):
    global _interval_provider
    _interval_provider = provider


# --- small file helpers ---

def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


# --- timestamps: local naive <-> UTC on the wire, anywhere inside a record ---

def _convert(value, matches, convert):
    if isinstance(value, dict):
        return {k: _convert(v, matches, convert) for k, v in value.items()}
    if isinstance(value, list):
        return [_convert(v, matches, convert) for v in value]
    if isinstance(value, str) and matches.match(value):
        return convert(value)
    return value


def to_wire(value):
    return _convert(value, _NAIVE_ISO, sync_client._to_wire_ts)


def from_wire(value):
    return _convert(value, _AWARE_ISO, sync_client._from_wire_ts)


def history_entry_to_wire(entry):
    return to_wire(entry)


def history_entry_from_wire(data):
    return from_wire(data)


# --- gather / apply: finished sessions ---

def _gather_history():
    watermark = _read(HISTORY_PUSHED_PATH)
    entries = session_history.entries_ended_after(watermark)
    records = []
    for entry in entries:
        stamp = session_history.sync_stamp(entry) or entry.get("startTime")
        if not stamp:
            continue
        records.append({
            "table_name": HISTORY_TABLE,
            "sync_id": session_history.entry_id(entry),
            "data": history_entry_to_wire(entry),
            "device_id": device_id.get_device_id(),
            "updated_at": sync_client._to_wire_ts(stamp),
            "is_deleted": False,
        })
    newest = max((session_history.sync_stamp(e) for e in entries), default="") or None
    return records, newest


def _apply_history(records):
    entries = []
    for record in records:
        data = record.get("data")
        if record.get("is_deleted") or not isinstance(data, dict):
            continue
        if not isinstance(data.get("startTime"), str) or not isinstance(data.get("endTime"), str):
            continue
        try:
            entry = history_entry_from_wire(data)
            entry["sessionId"] = entry.get("sessionId") or record["sync_id"]
            entries.append(entry)
        except Exception:
            logger.exception("sync_live: skipped a malformed history record")
    return session_history.merge_remote(entries) or 0


# --- gather / apply: the running session ---

def _shift(iso, seconds):
    return (datetime.fromisoformat(iso) + timedelta(seconds=seconds)).isoformat()


def _review_problem_sync_id(local_id):
    if local_id is None:
        return None
    with calendar_store._lock:
        review_store._get_conn()
        return sync_client._lookup_sync_id(calendar_store._get_conn(), "review_problems", local_id)


def _review_problem_local_id(sync_id):
    if not sync_id:
        return None
    with calendar_store._lock:
        review_store._get_conn()
        row = calendar_store._get_conn().execute(
            "SELECT id FROM review_problems WHERE sync_id = ? AND is_deleted = 0", (sync_id,)
        ).fetchone()
    return row["id"] if row else None


def _sessions_in(state):
    return [state] + [p for p in state.get("parkedSessions") or [] if isinstance(p, dict)]


def live_state_to_wire(snapshot):
    """The running state as the other computer reads it: times in the cloud's
    clock (so a computer with a wrong clock still agrees on when it ends), and
    the one id that is just a row number on this computer replaced by the
    row's shared id."""
    offset = server_clock.offset_seconds()
    wire = _convert(
        {k: v for k, v in snapshot.items() if k != "syncUpdatedAt"}, _NAIVE_ISO,
        lambda value: _shift(sync_client._to_wire_ts(value), offset),
    )
    for session in _sessions_in(wire):
        session["reviewProblemSyncId"] = _review_problem_sync_id(session.get("reviewProblemId"))
        session["reviewProblemId"] = None
    return wire


def live_state_from_wire(data):
    if not isinstance(data, dict):
        return None
    offset = server_clock.offset_seconds()
    state = _convert(
        data, _AWARE_ISO, lambda value: sync_client._from_wire_ts(_shift(value, -offset))
    )
    for session in _sessions_in(state):
        session["reviewProblemId"] = _review_problem_local_id(session.pop("reviewProblemSyncId", None))
    return state


def _gather_live():
    """The running state, if it changed here since it was last sent."""
    stamp = session_manager.local_stamp()
    if not stamp or not server_clock.is_newer(stamp, _read(LIVE_PUSHED_PATH)):
        return [], None
    snapshot = session_manager.export_live_state()
    stamp = snapshot.get("syncUpdatedAt") or stamp
    return [{
        "table_name": LIVE_TABLE,
        "sync_id": LIVE_SYNC_ID,
        "data": live_state_to_wire(snapshot),
        "device_id": device_id.get_device_id(),
        "updated_at": stamp,
        "is_deleted": False,
    }], stamp


def _apply_live(records):
    for record in records:
        if record.get("sync_id") != LIVE_SYNC_ID:
            continue
        try:
            state = live_state_from_wire(record.get("data"))
            if state is None:
                continue
            outcome = session_manager.apply_remote_state(state, record.get("updated_at"))
            if outcome == "applied":
                # Already the cloud's version: nothing to send back.
                _write(LIVE_PUSHED_PATH, record["updated_at"])
        except Exception:
            logger.exception("sync_live: could not apply the shared session state")


# --- gather / apply: a review being timed on its own ---

_pending_review = None     # a shared review whose problem has not reached this computer yet


def _gather_review():
    stamp = review_store.review_stamp()
    if not stamp or not server_clock.is_newer(stamp, _read(REVIEW_PUSHED_PATH)):
        return [], None
    exported = review_store.export_active_review()
    offset = server_clock.offset_seconds()
    wire = {"endedToken": exported["endedToken"], "review": None}
    review = exported["review"]
    if review is not None:
        problem_sync_id = _review_problem_sync_id(review["problemId"])
        if not problem_sync_id:
            return [], None          # the problem has not been synced yet: try again next pass
        shifted = _convert(
            {k: v for k, v in review.items() if k != "problemId"}, _NAIVE_ISO,
            lambda value: _shift(sync_client._to_wire_ts(value), offset),
        )
        wire["review"] = {**shifted, "problemSyncId": problem_sync_id}
    stamp = exported["stamp"] or stamp
    return [{
        "table_name": REVIEW_TABLE, "sync_id": LIVE_SYNC_ID, "data": wire,
        "device_id": device_id.get_device_id(), "updated_at": stamp, "is_deleted": False,
    }], stamp


def _apply_review(records):
    global _pending_review
    for record in records:
        if record.get("sync_id") != LIVE_SYNC_ID or not isinstance(record.get("data"), dict):
            continue
        try:
            data = record["data"]
            review = data.get("review")
            if review is not None:
                if not isinstance(review, dict):
                    continue
                offset = server_clock.offset_seconds()
                local = _convert(
                    review, _AWARE_ISO, lambda value: sync_client._from_wire_ts(_shift(value, -offset))
                )
                local["problemId"] = _review_problem_local_id(local.pop("problemSyncId", None))
                if local["problemId"] is None:
                    _pending_review = record      # wait for the problem to arrive
                    continue
                review = local
            _pending_review = None
            outcome = review_store.apply_remote_review(review, data.get("endedToken"), record.get("updated_at"))
            if outcome == "applied":
                _write(REVIEW_PUSHED_PATH, record["updated_at"])
        except Exception:
            logger.exception("sync_live: could not apply the shared review")


# --- gather / apply: the QuickNote ---

def _gather_quicknote():
    exported = quicknote_store.export()
    stamp = exported["updatedAt"]
    if not stamp or not server_clock.is_newer(stamp, _read(QUICKNOTE_PUSHED_PATH)):
        return [], None
    return [{
        "table_name": QUICKNOTE_TABLE, "sync_id": "note", "data": {"items": exported["items"]},
        "device_id": device_id.get_device_id(), "updated_at": stamp, "is_deleted": False,
    }], stamp


def _apply_quicknote(records):
    for record in records:
        data = record.get("data")
        if record.get("sync_id") != "note" or not isinstance(data, dict):
            continue
        try:
            if quicknote_store.apply_remote(data.get("items"), record.get("updated_at")):
                _write(QUICKNOTE_PUSHED_PATH, record["updated_at"])
        except Exception:
            logger.exception("sync_live: could not apply the shared QuickNote")


# --- gather / apply: the talk with Claude, typed and spoken ---

def _gather_chat():
    """Only lines said on this computer, each once: one row per line."""
    import coach
    import voice
    mark = _read(CHAT_PUSHED_PATH)
    rows = [("thread", m.get("at"), m) for m in coach.thread()]
    rows += [("spoken", datetime.fromtimestamp(r["stamp"]).isoformat(), r) for r in voice.kept() if r.get("stamp")]
    records, newest = {}, mark      # by sync_id: the cloud refuses a whole batch that names one row twice
    for kind, at, row in rows:
        if row.get("far") or not isinstance(at, str) or at <= (mark or ""):
            continue
        key = f"{device_id.get_device_id()}|{kind}|{at}|{row.get('who')}|{zlib.crc32(str(row.get('text')).encode())}"
        records[key] = ({"table_name": CHAT_TABLE, "sync_id": key,
                        "data": {"kind": kind, "row": to_wire(row)}, "device_id": device_id.get_device_id(),
                        "updated_at": sync_client._to_wire_ts(at), "is_deleted": False})
        newest = max(newest or "", at)
    return list(records.values()), newest if records else None


def _apply_chat(records):
    import coach
    import voice
    by_kind = {"thread": [], "spoken": []}
    for record in records:
        data = record.get("data")
        if record.get("is_deleted") or record.get("device_id") == device_id.get_device_id() or not isinstance(data, dict):
            continue
        row = data.get("row")
        if data.get("kind") in by_kind and isinstance(row, dict) and isinstance(row.get("text"), str) and row.get("who"):
            by_kind[data["kind"]].append(from_wire(row))
    try:
        if by_kind["thread"]:
            coach.merge_remote(by_kind["thread"])
        if by_kind["spoken"]:
            voice.merge_spoken(by_kind["spoken"])
    except Exception:
        logger.exception("sync_live: could not apply the other computer's talk")


# --- gather / apply: the nightly plans and what plan_ml has learned ---

def _gather_plans():
    after = _read(PLANS_PUSHED_PATH)
    days = plan_store.export_days(after)
    if not days:
        return [], None
    newest = days[0]["updatedAt"]
    records = []
    for entry in days:
        if server_clock.is_newer(entry["updatedAt"], newest):
            newest = entry["updatedAt"]
        records.append({
            "table_name": PLANS_TABLE, "sync_id": entry["day"],
            "data": {"items": entry["items"], "madeAt": entry["madeAt"], "noteMeta": entry["noteMeta"]},
            "device_id": device_id.get_device_id(), "updated_at": entry["updatedAt"], "is_deleted": False,
        })
    return records, newest


def _apply_plans(records):
    for record in records:
        data = record.get("data")
        if not isinstance(data, dict):
            continue
        try:
            if plan_store.apply_remote_day(record.get("sync_id"), data.get("items"), data.get("madeAt"),
                                           record.get("updated_at"), data.get("noteMeta")):
                _write(PLANS_PUSHED_PATH, record["updated_at"])
        except Exception:
            logger.exception("sync_live: could not apply a shared plan")


def _example_id(line):
    import hashlib
    return hashlib.sha1(plan_ml.normalize(line).encode("utf-8")).hexdigest()[:20]


def _gather_plan_examples():
    """One record per taught line, so two computers teaching different lines never overwrite each other."""
    after = _read(PLAN_EXAMPLES_PUSHED_PATH)
    records, newest = [], None
    for example in plan_ml.export_examples()["items"]:
        stamp = example.get("at")
        if not isinstance(stamp, str) or not server_clock.is_newer(stamp, after):
            continue
        if newest is None or server_clock.is_newer(stamp, newest):
            newest = stamp
        records.append({
            "table_name": PLAN_EXAMPLES_TABLE, "sync_id": _example_id(example["line"]), "data": example,
            "device_id": device_id.get_device_id(), "updated_at": stamp, "is_deleted": False,
        })
    return records, newest


def _apply_plan_examples(records):
    lessons = [r.get("data") for r in records if isinstance(r.get("data"), dict)]
    if not lessons:
        return
    try:
        plan_ml.apply_remote_examples(lessons)
    except Exception:
        logger.exception("sync_live: could not merge the shared plan examples")


# --- gather / apply: the Scribe board ---

_scribe_images_wanted = False     # set when new layers arrived: their images still have to be fetched


def _gather_scribe():
    if not scribe_store.is_settled():
        return [], None
    exported = scribe_store.export()
    if not exported:
        return [], None
    stamp = exported["updatedAt"]
    if not server_clock.is_newer(stamp, _read(SCRIBE_PUSHED_PATH)):
        return [], None
    return [{
        "table_name": SCRIBE_TABLE, "sync_id": "board", "data": {"layers": exported["layers"]},
        "device_id": device_id.get_device_id(), "updated_at": stamp, "is_deleted": False,
    }], stamp


def _apply_scribe(records):
    global _scribe_images_wanted
    for record in records:
        data = record.get("data")
        if record.get("sync_id") != "board" or not isinstance(data, dict):
            continue
        try:
            if scribe_store.apply_remote(data.get("layers"), record.get("updated_at")):
                _write(SCRIBE_PUSHED_PATH, record["updated_at"])
                _scribe_images_wanted = True
        except Exception:
            logger.exception("sync_live: could not apply the shared Scribe board")


def _fetch_scribe_images(client, token, user_id):
    """Images of newly arrived layers: fetched now, then the board repaints."""
    global _scribe_images_wanted
    if not _scribe_images_wanted:
        return
    _scribe_images_wanted = False
    sync_photos.download_missing(client, token, user_id)
    scribe_store.notify_remote()


# --- gather / apply: saved defaults ---

def _gather_settings():
    exported = config.export_shared_settings()
    stamp = exported["stamp"]
    if not stamp or not server_clock.is_newer(stamp, _read(SETTINGS_PUSHED_PATH)):
        return [], None
    return [{
        "table_name": SETTINGS_TABLE, "sync_id": "defaults", "data": {"settings": exported["settings"]},
        "device_id": device_id.get_device_id(), "updated_at": stamp, "is_deleted": False,
    }], stamp


def _apply_settings(records):
    for record in records:
        data = record.get("data")
        if record.get("sync_id") != "defaults" or not isinstance(data, dict):
            continue
        try:
            before = config.load_config().get("theme")
            if config.apply_remote_settings(data.get("settings"), record.get("updated_at")):
                _write(SETTINGS_PUSHED_PATH, record["updated_at"])
                if config.load_config().get("theme") != before:
                    import theme
                    theme.notify_remote()
        except Exception:
            logger.exception("sync_live: could not apply the shared defaults")


# --- gather / apply: screen time, one row per computer per day ---

_last_screentime_push = 0.0


def _gather_screentime():
    """This computer's days whose totals changed since they were last sent.
    Returns (records, {day: fingerprint}) -- empty until a minute has passed."""
    global _last_screentime_push
    if _last_screentime_push and time.monotonic() - _last_screentime_push < SCREENTIME_PUSH_SECONDS:
        return [], {}
    try:
        with open(SCREENTIME_PUSHED_PATH, "r", encoding="utf-8") as f:
            sent = json.load(f)
        sent = sent if isinstance(sent, dict) else {}
    except (OSError, json.JSONDecodeError):
        sent = {}
    me = device_id.get_device_id()
    records, fingerprints = [], {}
    for day, bucket in screentime_store.export_days().items():
        if not (bucket["apps"] or bucket["domains"]):
            continue
        fingerprint = hashlib.sha1(json.dumps(bucket, sort_keys=True).encode("utf-8")).hexdigest()
        if sent.get(day) == fingerprint:
            continue
        fingerprints[day] = fingerprint
        records.append({
            "table_name": SCREENTIME_TABLE, "sync_id": f"{me}:{day}",
            "data": {"deviceId": me, "deviceName": platform.node() or "Computer", "day": day, **bucket},
            "device_id": me, "updated_at": server_clock.next_stamp(), "is_deleted": False,
        })
    return records, fingerprints


def _remember_screentime_sent(fingerprints):
    global _last_screentime_push
    _last_screentime_push = time.monotonic()
    if not fingerprints:
        return
    try:
        with open(SCREENTIME_PUSHED_PATH, "r", encoding="utf-8") as f:
            sent = json.load(f)
        sent = sent if isinstance(sent, dict) else {}
    except (OSError, json.JSONDecodeError):
        sent = {}
    sent.update(fingerprints)
    _write(SCREENTIME_PUSHED_PATH, json.dumps(sent))


def _apply_screentime(records):
    me = device_id.get_device_id()
    for record in records:
        data = record.get("data")
        if record.get("is_deleted") or not isinstance(data, dict) or data.get("deviceId") == me:
            continue
        screentime_store.merge_remote_day(
            data.get("deviceId"), data.get("deviceName"), data.get("day"), data.get("apps"), data.get("domains")
        )


# --- one pass ---

def _apply(records):
    multi_device.note_records(records)
    by_table = {}
    for record in records:
        by_table.setdefault(record["table_name"], []).append(record)
    _apply_history(by_table.get(HISTORY_TABLE, []))
    _apply_live(by_table.get(LIVE_TABLE, []))
    _apply_review(([_pending_review] if _pending_review else []) + by_table.get(REVIEW_TABLE, []))
    _apply_screentime(by_table.get(SCREENTIME_TABLE, []))
    _apply_settings(by_table.get(SETTINGS_TABLE, []))
    _apply_quicknote(by_table.get(QUICKNOTE_TABLE, []))
    _apply_scribe(by_table.get(SCRIBE_TABLE, []))
    _apply_plans(by_table.get(PLANS_TABLE, []))
    _apply_plan_examples(by_table.get(PLAN_EXAMPLES_TABLE, []))
    _apply_chat(by_table.get(CHAT_TABLE, []))


def tick():
    """One push-and-pull pass. Returns None on success or a short reason."""
    if not auth_manager.is_logged_in():
        return "not logged in"
    token = auth_manager.get_access_token()
    user = auth_manager.get_current_user()
    if not token or not user or not sync_client._check_sync_owner(user["id"]):
        return "not signed in as this device's account"

    push_records, history_watermark = _gather_history()
    live_records, live_stamp = _gather_live()
    push_records += live_records
    review_records, review_stamp = _gather_review()
    push_records += review_records
    settings_records, settings_stamp = _gather_settings()
    push_records += settings_records
    note_records, note_stamp = _gather_quicknote()
    push_records += note_records
    scribe_records, scribe_stamp = _gather_scribe()
    push_records += scribe_records
    plan_records, plan_stamp = _gather_plans()
    push_records += plan_records
    example_records, example_stamp = _gather_plan_examples()
    push_records += example_records
    chat_records, chat_stamp = _gather_chat()
    push_records += chat_records
    screentime_records, screentime_fingerprints = _gather_screentime()
    push_records += screentime_records
    refreshed = False
    while True:
        try:
            with httpx.Client(timeout=15.0) as client:
                sync_cloud.ensure_ready(client, token)
                if scribe_records:
                    sync_photos.upload_missing(client, token, user["id"])   # images before the layers that use them
                sync_cloud.push(client, token, user["id"], push_records)
                records, cursor = sync_cloud.pull(client, token, _read(CURSOR_PATH), tables=LANE_TABLES)
            break
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 401 and not refreshed:
                refreshed = True
                if auth_manager.refresh_access_token():
                    token = auth_manager.get_access_token()
                    if token:
                        continue
            return f"cloud answered {exc.response.status_code}"
        except (httpx.HTTPError, sync_cloud.NotConfigured) as exc:
            return f"unreachable: {type(exc).__name__}"

    if history_watermark:
        _write(HISTORY_PUSHED_PATH, history_watermark)
    if live_stamp:
        _write(LIVE_PUSHED_PATH, live_stamp)
    if review_stamp:
        _write(REVIEW_PUSHED_PATH, review_stamp)
    if settings_stamp:
        _write(SETTINGS_PUSHED_PATH, settings_stamp)
    if note_stamp:
        _write(QUICKNOTE_PUSHED_PATH, note_stamp)
    if scribe_stamp:
        _write(SCRIBE_PUSHED_PATH, scribe_stamp)
    if plan_stamp:
        _write(PLANS_PUSHED_PATH, plan_stamp)
    if example_stamp:
        _write(PLAN_EXAMPLES_PUSHED_PATH, example_stamp)
    if chat_stamp:
        _write(CHAT_PUSHED_PATH, chat_stamp)
    _remember_screentime_sent(screentime_fingerprints)
    _apply(records)
    try:
        with httpx.Client(timeout=30.0) as client:
            _fetch_scribe_images(client, token, user["id"])
    except httpx.HTTPError:
        global _scribe_images_wanted
        _scribe_images_wanted = True        # try again next pass
    if cursor:
        _write(CURSOR_PATH, cursor)
    return None


# --- the loop ---

session_manager.add_change_listener(lambda: _wake.set())
review_store.add_change_listener(lambda: _wake.set())
config.add_change_listener(lambda: _wake.set())
quicknote_store.add_change_listener(lambda: _wake.set())
plan_store.add_change_listener(lambda: _wake.set())
plan_ml.add_change_listener(lambda: _wake.set())
scribe_store.add_change_listener(lambda: _wake.set())


def enable():
    global _enabled
    _enabled = True
    _wake.set()


def disable():
    global _enabled
    _enabled = False


def poke():
    """Run a pass now instead of waiting out the interval."""
    _wake.set()


def start(stop_event):
    thread = threading.Thread(target=_run, args=(stop_event,), daemon=True)
    thread.start()
    return thread


def _run(stop_event):
    failures = 0
    last_problem = None
    while not stop_event.is_set():
        # Cleared before the pass, not after the wait: a change made while the pass
        # runs (or right as the wait ends) must still cut the next wait short.
        _wake.clear()
        problem = None
        if _enabled:
            try:
                problem = tick()
            except Exception:
                logger.exception("sync_live: pass crashed")
                problem = "crashed"
        failures = failures + 1 if problem and problem != "not logged in" else 0
        if problem != last_problem and problem and problem != "not logged in":
            logger.warning("sync_live: %s (will keep trying quietly)", problem)
        last_problem = problem
        try:
            base_wait = _interval_provider()
        except Exception:
            base_wait = POLL_SECONDS
        wait = min(MAX_BACKOFF_SECONDS, base_wait * (2 ** min(failures, 4)))
        _wake.wait(wait)
