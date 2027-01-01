"""Phase 4 Part A -- gathers local changes and exchanges them with
Supabase (auth_manager.py handles login; sync_cloud.py is the thin HTTP layer
that talks straight to Supabase, no separate server to host).

sync_now() is the only thing callers (the future UI, sync_scheduler.py,
scripts/manual_sync_check.py) need. It:
  1. Requires auth_manager.is_logged_in() -- returns a failure SyncResult
     (not_logged_in=True) rather than raising if not.
  2. Reads the last successful sync's watermark from private/last_sync.txt
     (this device's own clock; only decides what to PUSH).
  3. Gathers every local record changed since that watermark, across
     tasks.json, board.json, and calendar.db's events/reminders/
     focus_profiles/review_* tables.
  4. Pushes them (and any new photos) to Supabase.
  5. Pulls everything the SERVER stamped after private/pull_cursor.txt (the
     server's own clock, so a device with a wrong clock can't hide rows) and
     applies it locally, last-write-wins, then fetches any missing photos.
  6. On success, advances both watermarks and returns counts.

Never raises out to a caller -- any network/server problem is caught and
turned into a failure SyncResult, logged via calendar_log's shared logger
(the same one calendar_store/review_store already use for background-
thread failures that must never crash the app).

Timestamps: every local store already writes naive datetime.now().iso-
format() strings in the machine's own local time (see tasks_store.py/
board_store.py/calendar_store.py/review_store.py) -- this module does not
change that. It only converts at the wire boundary: _to_wire_ts()/
_from_wire_ts() translate between that local-naive format and the aware
UTC ISO format sync_server expects (both for record updated_at values and
for the ?since= watermark), so every existing write path and every
existing "changed since" comparison elsewhere in the app is untouched.

Review tables (review_topics/review_subjects/review_problems/
review_sessions) use INTEGER PRIMARY KEY locally, which collides across
devices, so they carry a separate sync_id column (review_store.py's
_add_sync_columns()). Child rows reference their parent via the parent's
sync_id (not the local integer FK) in the pushed `data`, and applying a
pulled child record resolves that sync_id back to a local integer id via
a lookup -- see _apply_review_subjects/_apply_review_problems/
_apply_review_sessions. Rows created before Phase 4's write-path wiring
(review_store.py) can still have a NULL sync_id; _ensure_row_sync_meta()
mints and saves one lazily the first time such a row is gathered.

Deletes: review_store.delete_topic() tombstones the topic and the receiving
device cascades its subjects/problems/sessions away; tasks, board items and
events carry their own is_deleted flag.

Photos (board attachments and review problem photos) travel through a private
Supabase Storage bucket, see sync_photos.py. Records carry only the photo's
file name (never an absolute path from another machine).
"""
import logging
import os
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from dotenv import load_dotenv

import auth_manager
import board_store
import devices_store
import score_store
import calendar_store
import device_id
import multi_device
import review_store
import server_clock
import sync_cloud
import sync_photos
import tasks_store
from calendar_log import logger as calendar_logger
import paths

logger = logging.getLogger("carmen_sync")


class _log_record_failure:
    """Wraps one pulled record's apply step so a failure logs exactly
    which record it choked on (table_name/sync_id/device_id) and the
    real exception with its traceback -- e.g. leftover malformed test
    data in sync_records missing a field a real client always sends
    (confirmed cause of a real KeyError crash: a hand-crafted curl test
    event with no start/end).

    Suppresses the exception rather than re-raising: one bad record
    (malformed, wrong types, a stale manual-test row) must not block
    every other record in the same pull batch from applying. Sets
    self.failed so the caller can count it separately from a normal
    last-write-wins skip."""

    def __init__(self, record):
        self.record = record
        self.failed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            return False
        logger.exception(
            "sync_client: failed applying pulled record table_name=%s sync_id=%s device_id=%s data=%r",
            self.record.get("table_name"), self.record.get("sync_id"),
            self.record.get("device_id"), self.record.get("data"),
        )
        self.failed = True
        return True

# httpx logs one INFO line per outgoing request -- with push/pull making
# one request per changed record, that floods any terminal where the
# root/httpx logger ends up at INFO (sync_server's uvicorn process,
# scripts/manual_sync_check.py, or the main app if it ever configures
# logging that broadly). Quiet httpx specifically here, at the point
# this module actually starts making those requests, so every caller of
# sync_client gets this for free instead of each needing its own fix.
logging.getLogger("httpx").setLevel(logging.WARNING)

ENV_PATH = paths.private_path(".env")
load_dotenv(ENV_PATH)

# How often sync_scheduler.py's background timer calls sync_now(). A named
# constant instead of a literal in sync_scheduler.py so it's discoverable
# from the module that actually defines what "syncing" means.
SYNC_INTERVAL_SECONDS = 5 * 60

LAST_SYNC_PATH = paths.private_path("last_sync.txt")
_cached_last_sync = None

# The pull cursor is a timestamp the SERVER wrote (server_updated_at of the
# newest row seen), kept apart from the watermark above, which is this
# device's own clock and only decides what is worth pushing.
PULL_CURSOR_PATH = paths.private_path("pull_cursor.txt")

# Which account the local data (and the last_sync watermark above) belongs
# to. Without this, signing out and into a different account on the same
# install pushes the first account's edited records into the second
# account's cloud storage and pulls with the first account's watermark, so
# the second account's older cloud data is never delivered.
SYNC_OWNER_PATH = paths.private_path("sync_owner.txt")


def _check_sync_owner(user_id):
    """True if the local data may sync as user_id. The first account to sync
    claims it (this also adopts existing installs); a different account is
    refused rather than mixing the two accounts' data."""
    try:
        with open(SYNC_OWNER_PATH, "r", encoding="utf-8") as f:
            owner = f.read().strip()
    except OSError:
        owner = ""
    if owner:
        return owner == user_id
    os.makedirs(os.path.dirname(SYNC_OWNER_PATH), exist_ok=True)
    with open(SYNC_OWNER_PATH, "w", encoding="utf-8") as f:
        f.write(user_id)
    return True

REVIEW_TABLES = ("review_topics", "review_subjects", "review_problems", "review_sessions")


@dataclass
class SyncResult:
    success: bool
    pushed: int
    pulled: int
    skipped: int
    error: Optional[str]
    not_logged_in: bool = False
    # Pulled records that failed to apply (malformed/incomplete data, a
    # missing required field, etc.) -- distinct from `skipped`, which
    # means "correctly skipped because the local copy is already newer."
    # A nonzero failed count means real data didn't make it in; check the
    # log for exactly which record and why (see _log_record_failure).
    failed: int = 0


# --- watermark persistence (private/last_sync.txt, mirrors device_id.py's
# single-value cache-file pattern) ---

def _load_last_sync():
    global _cached_last_sync
    if _cached_last_sync is not None:
        return _cached_last_sync
    if os.path.exists(LAST_SYNC_PATH):
        try:
            with open(LAST_SYNC_PATH, "r", encoding="utf-8") as f:
                value = f.read().strip()
            if value:
                _cached_last_sync = value
                return value
        except OSError:
            pass
    return None


def _load_pull_cursor():
    try:
        with open(PULL_CURSOR_PATH, "r", encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


SCORE_RESYNC_MARKER = paths.private_path("score_resync_v1.txt")


def _first_score_pull():
    """True once per computer. Score events other computers pushed before this computer knew how to read
    them were stepped over by the pull cursor, so the very first pull after the upgrade starts from
    the beginning (applying a record twice is a no-op), then never again."""
    if os.path.exists(SCORE_RESYNC_MARKER):
        return False
    try:
        os.makedirs(os.path.dirname(SCORE_RESYNC_MARKER), exist_ok=True)
        with open(SCORE_RESYNC_MARKER, "w", encoding="utf-8") as f:
            f.write("1")
    except OSError:
        return False
    return True


def _save_pull_cursor(server_ts):
    os.makedirs(os.path.dirname(PULL_CURSOR_PATH), exist_ok=True)
    tmp_path = PULL_CURSOR_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(server_ts)
    os.replace(tmp_path, PULL_CURSOR_PATH)


def _save_last_sync(wire_ts):
    global _cached_last_sync
    os.makedirs(os.path.dirname(LAST_SYNC_PATH), exist_ok=True)
    tmp_path = LAST_SYNC_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(wire_ts)
    os.replace(tmp_path, LAST_SYNC_PATH)
    _cached_last_sync = wire_ts


# --- timestamp conversion (local-naive <-> wire aware-UTC) ---

def _to_wire_ts(local_iso):
    if not local_iso:
        return None
    naive = datetime.fromisoformat(local_iso)
    return naive.astimezone().astimezone(timezone.utc).isoformat()


def _from_wire_ts(wire_iso):
    if not wire_iso:
        return None
    aware = datetime.fromisoformat(wire_iso.replace("Z", "+00:00"))
    return aware.astimezone().replace(tzinfo=None).isoformat()


def _is_newer(candidate_iso, cutoff_iso):
    if not candidate_iso:
        return False
    if not cutoff_iso:
        return True
    return _naive_local(candidate_iso) > _naive_local(cutoff_iso)


def _naive_local(iso):
    """Some stores write local time with no zone, others UTC with one; compare them on the same footing."""
    when = datetime.fromisoformat(iso)
    return when.astimezone().replace(tzinfo=None) if when.tzinfo else when


# --- gather: tasks.json / board.json ---

def _gather_json_store(records_source, table_name, id_field, cutoff_local):
    records = []
    for item in records_source:
        updated_at = item.get("updatedAt")
        if not _is_newer(updated_at, cutoff_local):
            continue
        data = {k: v for k, v in item.items() if k not in (id_field, "updatedAt", "deviceId", "isDeleted")}
        records.append({
            "table_name": table_name,
            "sync_id": item[id_field],
            "data": data,
            "device_id": item.get("deviceId") or device_id.get_device_id(),
            "updated_at": _to_wire_ts(updated_at),
            "is_deleted": bool(item.get("isDeleted")),
        })
    return records


def _gather_tasks(cutoff_local):
    return _gather_json_store(tasks_store.load_tasks(include_deleted=True), "tasks", "id", cutoff_local)


def _gather_board(cutoff_local):
    records = _gather_json_store(board_store.load_board(include_deleted=True), "board", "id", cutoff_local)
    for record in records:
        record["data"] = sync_photos.to_wire(record["data"])
    return records


# --- gather: calendar.db (events / reminders / focus_profiles) ---

def _gather_events(conn, cutoff_local):
    if cutoff_local:
        rows = conn.execute("SELECT * FROM events WHERE updated_at > ?", (cutoff_local,)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM events").fetchall()
    records = []
    for row in rows:
        data = {
            "title": row["title"], "start": row["start"], "end": row["end"],
            "allDay": bool(row["all_day"]), "color": row["color"], "notes": row["notes"],
            "rrule": row["rrule"], "createdAt": row["created_at"],
        }
        records.append({
            "table_name": "events",
            "sync_id": row["id"],
            "data": data,
            "device_id": row["device_id"] or device_id.get_device_id(),
            "updated_at": _to_wire_ts(row["updated_at"]),
            "is_deleted": row["deleted_at"] is not None,
        })
    return records


def _gather_reminders(conn, cutoff_local):
    if cutoff_local:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE updated_at IS NULL OR updated_at > ?", (cutoff_local,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM reminders").fetchall()
    records = []
    for row in rows:
        updated_at = row["updated_at"] or datetime.now().isoformat()
        data = {"eventId": row["event_id"], "offsetMinutes": row["offset_minutes"]}
        records.append({
            "table_name": "reminders",
            "sync_id": row["id"],
            "data": data,
            "device_id": row["device_id"] or device_id.get_device_id(),
            "updated_at": _to_wire_ts(updated_at),
            "is_deleted": bool(row["is_deleted"]),
        })
    return records


def _gather_focus_profiles(conn, cutoff_local):
    if cutoff_local:
        rows = conn.execute(
            "SELECT * FROM focus_profiles WHERE updated_at IS NULL OR updated_at > ?", (cutoff_local,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM focus_profiles").fetchall()
    records = []
    for row in rows:
        updated_at = row["updated_at"] or datetime.now().isoformat()
        data = {
            "eventId": row["event_id"], "enabled": bool(row["enabled"]), "lockMode": row["lock_mode"],
            "processBlocklist": row["process_blocklist"], "domainWhitelist": row["domain_whitelist"],
            "warningMinutes": row["warning_minutes"],
        }
        records.append({
            "table_name": "focus_profiles",
            "sync_id": row["event_id"],
            "data": data,
            "device_id": row["device_id"] or device_id.get_device_id(),
            "updated_at": _to_wire_ts(updated_at),
            "is_deleted": bool(row["is_deleted"]),
        })
    return records


# --- gather: calendar.db (review_topics / review_subjects / review_problems / review_sessions) ---

def _lookup_sync_id(conn, table, local_id):
    if local_id is None:
        return None
    row = conn.execute(f"SELECT sync_id FROM {table} WHERE id = ?", (local_id,)).fetchone()
    return row["sync_id"] if row else None


def _ensure_row_sync_meta(conn, table, row):
    """Mints sync_id/updated_at/device_id for a row that predates Phase 4's
    review_store write-path wiring (still possible for anything created
    between the Phase 2 migration and that fix). Returns the current
    (possibly just-written) values."""
    sync_id = row["sync_id"]
    updated_at = row["updated_at"]
    dev = row["device_id"]
    changed = False
    if not sync_id:
        sync_id = uuid.uuid4().hex
        changed = True
    if not updated_at:
        updated_at = datetime.now().isoformat()
        changed = True
    if not dev:
        dev = device_id.get_device_id()
        changed = True
    if changed:
        conn.execute(
            f"UPDATE {table} SET sync_id = ?, updated_at = ?, device_id = ? WHERE id = ?",
            (sync_id, updated_at, dev, row["id"]),
        )
        conn.commit()
    return sync_id, updated_at, dev


def _gather_review_topics(conn, cutoff_local):
    rows = conn.execute("SELECT * FROM review_topics").fetchall()
    records = []
    for row in rows:
        needs_meta = not row["sync_id"] or not row["updated_at"] or not row["device_id"]
        if not needs_meta and not _is_newer(row["updated_at"], cutoff_local):
            continue
        sync_id, updated_at, dev = _ensure_row_sync_meta(conn, "review_topics", row)
        data = {"name": row["name"], "orderIndex": row["order_index"], "linkedTaskId": row["linked_task_id"]}
        records.append({
            "table_name": "review_topics", "sync_id": sync_id, "data": data,
            "device_id": dev, "updated_at": _to_wire_ts(updated_at), "is_deleted": bool(row["is_deleted"]),
        })
    return records


def _gather_review_subjects(conn, cutoff_local):
    rows = conn.execute("SELECT * FROM review_subjects").fetchall()      # deleted ones too: that is how a delete syncs
    records = []
    for row in rows:
        needs_meta = not row["sync_id"] or not row["updated_at"] or not row["device_id"]
        if not needs_meta and not _is_newer(row["updated_at"], cutoff_local):
            continue
        topic_sync_id = _lookup_sync_id(conn, "review_topics", row["topic_id"])
        if not topic_sync_id:
            logger.warning("sync_client: review_subject %s has no syncable parent topic, skipping push", row["id"])
            continue
        sync_id, updated_at, dev = _ensure_row_sync_meta(conn, "review_subjects", row)
        data = {
            "name": row["name"], "color": row["color"], "linkedTaskId": row["linked_task_id"],
            "topicSyncId": topic_sync_id,
        }
        records.append({
            "table_name": "review_subjects", "sync_id": sync_id, "data": data,
            "device_id": dev, "updated_at": _to_wire_ts(updated_at), "is_deleted": bool(row["is_deleted"]),
        })
    return records


def _gather_review_problems(conn, cutoff_local):
    rows = conn.execute("SELECT * FROM review_problems").fetchall()      # deleted ones too: that is how a delete syncs
    records = []
    for row in rows:
        needs_meta = not row["sync_id"] or not row["updated_at"] or not row["device_id"]
        if not needs_meta and not _is_newer(row["updated_at"], cutoff_local):
            continue
        topic_sync_id = _lookup_sync_id(conn, "review_topics", row["topic_id"])
        subject_sync_id = _lookup_sync_id(conn, "review_subjects", row["subject_id"])
        if not topic_sync_id or not subject_sync_id:
            logger.warning("sync_client: review_problem %s has no syncable parent topic/subject, skipping push", row["id"])
            continue
        sync_id, updated_at, dev = _ensure_row_sync_meta(conn, "review_problems", row)
        data = {
            "name": row["name"], "stars": row["stars"], "descriptionType": row["description_type"],
            "descriptionText": row["description_text"],
            "descriptionPhotoFile": sync_photos.file_name_from_path(row["description_photo_path"]),
            "descriptionLink": row["description_link"], "dateAdded": row["date_added"],
            "reviewCount": row["review_count"], "lastReviewedAt": row["last_reviewed_at"],
            "fastestTimeSeconds": row["fastest_time_seconds"], "fastestTimeIsSolved": row["fastest_time_is_solved"],
            "scheduleStage": row["schedule_stage"], "nextReviewDate": row["next_review_date"],
            "outOfRotation": row["out_of_rotation"], "originalDueDate": row["original_due_date"],
            "firstAttemptSeconds": row["first_attempt_seconds"], "firstAttemptShakiness": row["first_attempt_shakiness"],
            "firstAttemptSelfSolved": row["first_attempt_self_solved"],
            "topicSyncId": topic_sync_id, "subjectSyncId": subject_sync_id,
        }
        records.append({
            "table_name": "review_problems", "sync_id": sync_id, "data": data,
            "device_id": dev, "updated_at": _to_wire_ts(updated_at), "is_deleted": bool(row["is_deleted"]),
        })
    return records


def _gather_review_sessions(conn, cutoff_local):
    rows = conn.execute("SELECT * FROM review_sessions").fetchall()     # deleted ones too: the removal has to travel
    records = []
    for row in rows:
        needs_meta = not row["sync_id"] or not row["updated_at"] or not row["device_id"]
        if not needs_meta and not _is_newer(row["updated_at"], cutoff_local):
            continue
        problem_sync_id = _lookup_sync_id(conn, "review_problems", row["problem_id"])
        if not problem_sync_id:
            logger.warning("sync_client: review_session %s has no syncable parent problem, skipping push", row["id"])
            continue
        sync_id, updated_at, dev = _ensure_row_sync_meta(conn, "review_sessions", row)
        data = {
            "startedAt": row["started_at"], "finishedAt": row["finished_at"],
            "durationSeconds": row["duration_seconds"],
            "selfSolved": row["self_solved"], "shakiness": row["shakiness"],
            "problemSyncId": problem_sync_id,
        }
        records.append({
            "table_name": "review_sessions", "sync_id": sync_id, "data": data,
            "device_id": dev, "updated_at": _to_wire_ts(updated_at), "is_deleted": bool(row["is_deleted"]),
        })
    return records


def _gather_calendar_records(cutoff_local):
    """Everything in calendar.db, gathered under a single lock acquisition
    (calendar_store's own -- reused rather than a private one, same reason
    review_store.py shares it: the GUI thread and this sync call must never
    interleave writes on the same sqlite connection). Uses raw conn.execute
    throughout rather than calendar_store's/review_store's public
    functions, since those each acquire this same non-reentrant lock
    themselves."""
    with calendar_store._lock:
        review_store._get_conn()  # ensures the review_* tables exist even if the Review tab was never opened
        conn = calendar_store._get_conn()
        records = []
        records += _gather_events(conn, cutoff_local)
        records += _gather_reminders(conn, cutoff_local)
        records += _gather_focus_profiles(conn, cutoff_local)
        # Parent-before-child, since subjects/problems/sessions look up
        # their parent's sync_id from the current DB state.
        records += _gather_review_topics(conn, cutoff_local)
        records += _gather_review_subjects(conn, cutoff_local)
        records += _gather_review_problems(conn, cutoff_local)
        records += _gather_review_sessions(conn, cutoff_local)
        return records


def _gather_devices(cutoff_local):
    return _gather_json_store(devices_store.load(include_deleted=True), "devices", "id", cutoff_local)


def _gather_score(cutoff_local):
    """The Carmen Score ledger, one record per event (its key is its identity), so every computer shows one score."""
    score_store.stamp_unsynced()
    return _gather_json_store(score_store.events(), "score", "key", cutoff_local)


def _gather_all(cutoff_local):
    return (_gather_tasks(cutoff_local) + _gather_board(cutoff_local) + _gather_devices(cutoff_local)
            + _gather_score(cutoff_local)
            + _gather_calendar_records(cutoff_local))


# --- apply: tasks.json / board.json ---

def _is_real_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf")


def _clean_day_minutes(value):
    """{"MO": 30, ...}: only real weekday codes with positive numbers survive."""
    if not isinstance(value, dict):
        return {}
    return {
        code: minutes for code, minutes in value.items()
        if code in tasks_store.WEEKDAY_CODES and _is_real_number(minutes) and minutes > 0
    }


def _normalize_task(item):
    """Fills in defaults for fields a pulled task record lacks and replaces
    wrongly-typed values the UI does arithmetic on -- one malformed record
    must not be able to break the Tasks tab (and with it the whole window)."""
    import copy

    merged = copy.deepcopy(tasks_store.DEFAULT_TASK)
    merged.update(item)
    if not _is_real_number(merged.get("targetMinutes")) or merged["targetMinutes"] < 0:
        merged["targetMinutes"] = tasks_store.DEFAULT_TASK["targetMinutes"]
    for key, expected in (("name", str), ("color", str), ("recurrence", str), ("lockMode", str)):
        if not isinstance(merged.get(key), expected):
            merged[key] = tasks_store.DEFAULT_TASK[key]
    for key in ("weekdays", "processBlocklist", "browserProfileBlocklist", "domainWhitelist", "targetMinutesHistory"):
        if not isinstance(merged.get(key), list):
            merged[key] = list(tasks_store.DEFAULT_TASK[key])
    if not isinstance(merged.get("cashedInDates"), dict):
        merged["cashedInDates"] = {}
    # The Monday a two-week goal counts from: a date string or nothing.
    anchor = merged.get("periodAnchor")
    if anchor is not None:
        try:
            datetime.fromisoformat(anchor)
        except (TypeError, ValueError):
            merged["periodAnchor"] = None
    merged["dayMinutes"] = _clean_day_minutes(merged.get("dayMinutes"))
    days = merged.get("periodDays")
    if not (isinstance(days, int) and not isinstance(days, bool) and 2 <= days <= 366):
        merged["periodDays"] = None
    merged["targetMinutesHistory"] = [
        e for e in merged["targetMinutesHistory"]
        if isinstance(e, dict) and isinstance(e.get("date"), str) and _is_real_number(e.get("minutes"))
    ]
    for entry in merged["targetMinutesHistory"]:
        if "dayMinutes" in entry:
            entry["dayMinutes"] = _clean_day_minutes(entry["dayMinutes"])
    if not merged["targetMinutesHistory"]:
        merged["targetMinutesHistory"] = [
            {"date": (merged.get("createdAt") or datetime.now().isoformat())[:10], "minutes": merged["targetMinutes"]}
        ]
    return merged


def _normalize_board_item(item):
    import copy

    merged = copy.deepcopy(board_store.DEFAULT_BOARD_TASK)
    merged.update(item)
    imp = merged.get("importance")
    if not isinstance(imp, int) or isinstance(imp, bool) or not (1 <= imp <= 10):
        merged["importance"] = board_store.DEFAULT_BOARD_TASK["importance"]
    if not isinstance(merged.get("name"), str):
        merged["name"] = ""
    sync_photos.resolve_incoming("board", merged)
    for key in ("tags", "recurringDays"):
        if not isinstance(merged.get(key), list):
            merged[key] = []
    return merged


def _apply_json_store(records, load_fn, save_fn, id_field, normalize=None, lock=None):
    # lock: the store's own write lock. Its create/update/delete mutators all
    # hold it across their read-modify-write, so the apply below (which also
    # reads the whole file, merges, and rewrites it) must too -- otherwise a
    # local edit landing between this read and write is silently overwritten.
    if not records:
        return 0, 0, 0
    if lock is not None:
        with lock:
            return _apply_json_store(records, load_fn, save_fn, id_field, normalize=normalize)
    local = load_fn(include_deleted=True)
    index_by_id = {item[id_field]: i for i, item in enumerate(local)}
    applied = skipped = failed = 0
    changed = False
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            idx = index_by_id.get(record["sync_id"])
            existing = local[idx] if idx is not None else None
            if existing is not None and not _is_newer(incoming_updated_at, existing.get("updatedAt")):
                skipped += 1
                continue
            new_item = dict(record["data"])
            new_item[id_field] = record["sync_id"]
            new_item["updatedAt"] = incoming_updated_at
            new_item["deviceId"] = record["device_id"]
            new_item["isDeleted"] = record["is_deleted"]
            if normalize is not None:
                new_item = normalize(new_item)
            if idx is not None:
                local[idx] = new_item
            else:
                index_by_id[record["sync_id"]] = len(local)
                local.append(new_item)
            changed = True
            applied += 1
        if ctx.failed:
            failed += 1
    if changed:
        save_fn(local)
    return applied, skipped, failed


def _apply_tasks(records):
    return _apply_json_store(
        records, tasks_store.load_tasks, tasks_store.save_tasks, "id",
        normalize=_normalize_task, lock=tasks_store._lock,
    )


def _apply_devices(records):
    return _apply_json_store(records, devices_store.load, devices_store.save, "id", lock=devices_store._lock)


def _apply_score(records):
    return _apply_json_store(records, score_store.events, score_store.save_events, "key", lock=score_store._lock)


def _apply_board(records):
    return _apply_json_store(
        records, board_store.load_board, board_store.save_board, "id",
        normalize=_normalize_board_item, lock=board_store._lock,
    )


# --- apply: calendar.db ---

def _apply_events(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute("SELECT updated_at FROM events WHERE id = ?", (record["sync_id"],)).fetchone()
            if row and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            data = record["data"]
            # Reject unparsable times up front so a poison record is counted
            # as failed instead of being stored and breaking calendar views.
            datetime.fromisoformat(data["start"])
            datetime.fromisoformat(data["end"])
            deleted_at = incoming_updated_at if record["is_deleted"] else None
            conn.execute(
                """
                INSERT INTO events (id, title, start, end, all_day, color, notes, rrule, created_at, updated_at, deleted_at, device_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title, start=excluded.start, end=excluded.end, all_day=excluded.all_day,
                    color=excluded.color, notes=excluded.notes, rrule=excluded.rrule,
                    updated_at=excluded.updated_at, deleted_at=excluded.deleted_at, device_id=excluded.device_id
                """,
                (
                    record["sync_id"], data["title"], data["start"], data["end"], int(bool(data.get("allDay"))),
                    data.get("color", "#2d8cff"), data.get("notes", ""), data.get("rrule"),
                    data.get("createdAt") or incoming_updated_at, incoming_updated_at, deleted_at, record["device_id"],
                ),
            )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


def _apply_reminders(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute("SELECT updated_at FROM reminders WHERE id = ?", (record["sync_id"],)).fetchone()
            if row and row["updated_at"] and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            data = record["data"]
            conn.execute(
                """
                INSERT INTO reminders (id, event_id, offset_minutes, updated_at, device_id, is_deleted)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    event_id=excluded.event_id, offset_minutes=excluded.offset_minutes,
                    updated_at=excluded.updated_at, device_id=excluded.device_id, is_deleted=excluded.is_deleted
                """,
                (
                    record["sync_id"], data["eventId"], data["offsetMinutes"],
                    incoming_updated_at, record["device_id"], int(record["is_deleted"]),
                ),
            )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


def _apply_focus_profiles(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute(
                "SELECT updated_at FROM focus_profiles WHERE event_id = ?", (record["sync_id"],)
            ).fetchone()
            if row and row["updated_at"] and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            data = record["data"]
            conn.execute(
                """
                INSERT INTO focus_profiles
                    (event_id, enabled, lock_mode, process_blocklist, domain_whitelist, warning_minutes,
                     updated_at, device_id, is_deleted)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    enabled=excluded.enabled, lock_mode=excluded.lock_mode,
                    process_blocklist=excluded.process_blocklist, domain_whitelist=excluded.domain_whitelist,
                    warning_minutes=excluded.warning_minutes, updated_at=excluded.updated_at,
                    device_id=excluded.device_id, is_deleted=excluded.is_deleted
                """,
                (
                    record["sync_id"], int(bool(data.get("enabled"))), data.get("lockMode", "soft"),
                    data.get("processBlocklist", "[]"), data.get("domainWhitelist", "[]"), data.get("warningMinutes"),
                    incoming_updated_at, record["device_id"], int(record["is_deleted"]),
                ),
            )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


def _apply_review_topics(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute("SELECT id, updated_at FROM review_topics WHERE sync_id = ?", (record["sync_id"],)).fetchone()
            if row and row["updated_at"] and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            data = record["data"]
            if row and record["is_deleted"]:
                # A deleted topic takes its subjects/problems/sessions with it,
                # same as review_store.delete_topic() does locally.
                conn.execute(
                    "DELETE FROM review_sessions WHERE problem_id IN "
                    "(SELECT id FROM review_problems WHERE topic_id = ?)", (row["id"],),
                )
                conn.execute("DELETE FROM review_problems WHERE topic_id = ?", (row["id"],))
                conn.execute("DELETE FROM review_subjects WHERE topic_id = ?", (row["id"],))
            if row:
                conn.execute(
                    "UPDATE review_topics SET name=?, order_index=?, linked_task_id=?, updated_at=?, device_id=?, is_deleted=? "
                    "WHERE id=?",
                    (
                        data["name"], data["orderIndex"], data.get("linkedTaskId"),
                        incoming_updated_at, record["device_id"], int(record["is_deleted"]), row["id"],
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO review_topics (name, order_index, linked_task_id, sync_id, updated_at, device_id, is_deleted) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        data["name"], data["orderIndex"], data.get("linkedTaskId"),
                        record["sync_id"], incoming_updated_at, record["device_id"], int(record["is_deleted"]),
                    ),
                )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


def _apply_review_subjects(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            data = record["data"]
            topic_row = conn.execute(
                "SELECT id FROM review_topics WHERE sync_id = ? AND is_deleted = 0", (data.get("topicSyncId"),)
            ).fetchone()
            if not topic_row:
                logger.warning(
                    "sync_client: skipping pulled review_subject %s -- parent topic not found locally", record["sync_id"]
                )
                skipped += 1
                continue
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute("SELECT id, updated_at FROM review_subjects WHERE sync_id = ?", (record["sync_id"],)).fetchone()
            if row and row["updated_at"] and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            if row:
                conn.execute(
                    "UPDATE review_subjects SET topic_id=?, name=?, color=?, linked_task_id=?, "
                    "updated_at=?, device_id=?, is_deleted=? WHERE id=?",
                    (
                        topic_row["id"], data["name"], data["color"], data.get("linkedTaskId"),
                        incoming_updated_at, record["device_id"], int(record["is_deleted"]), row["id"],
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO review_subjects (topic_id, name, color, linked_task_id, sync_id, updated_at, device_id, is_deleted) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        topic_row["id"], data["name"], data["color"], data.get("linkedTaskId"),
                        record["sync_id"], incoming_updated_at, record["device_id"], int(record["is_deleted"]),
                    ),
                )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


_PROBLEM_FIELDS = (
    "name", "stars", "description_type", "description_text", "description_photo_path", "description_link",
    "date_added", "review_count", "last_reviewed_at", "fastest_time_seconds", "fastest_time_is_solved",
    "schedule_stage", "next_review_date", "first_attempt_seconds", "first_attempt_shakiness", "first_attempt_self_solved",
)


def _apply_review_problems(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            data = record["data"]
            topic_row = conn.execute(
                "SELECT id FROM review_topics WHERE sync_id = ? AND is_deleted = 0", (data.get("topicSyncId"),)
            ).fetchone()
            subject_row = conn.execute(
                "SELECT id FROM review_subjects WHERE sync_id = ? AND is_deleted = 0", (data.get("subjectSyncId"),)
            ).fetchone()
            if not topic_row or not subject_row:
                logger.warning(
                    "sync_client: skipping pulled review_problem %s -- parent topic/subject not found locally", record["sync_id"]
                )
                skipped += 1
                continue
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute("SELECT id, updated_at FROM review_problems WHERE sync_id = ?", (record["sync_id"],)).fetchone()
            if row and row["updated_at"] and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            values = (
                topic_row["id"], subject_row["id"], data["name"], data["stars"], data["descriptionType"],
                data.get("descriptionText"), sync_photos.resolve_incoming("review", dict(data)).get("descriptionPhotoPath"),
                data.get("descriptionLink"),
                data.get("dateAdded"), data.get("reviewCount", 0), data.get("lastReviewedAt"),
                data.get("fastestTimeSeconds"), data.get("fastestTimeIsSolved"),
                data.get("scheduleStage", 0), data.get("nextReviewDate"),
                data.get("firstAttemptSeconds"), data.get("firstAttemptShakiness"), data.get("firstAttemptSelfSolved"),
                int(data.get("outOfRotation") or 0), data.get("originalDueDate"),
            )
            if row:
                conn.execute(
                    """
                    UPDATE review_problems SET
                        topic_id=?, subject_id=?, name=?, stars=?, description_type=?,
                        description_text=?, description_photo_path=?, description_link=?,
                        date_added=?, review_count=?, last_reviewed_at=?,
                        fastest_time_seconds=?, fastest_time_is_solved=?,
                        schedule_stage=?, next_review_date=?,
                        first_attempt_seconds=?, first_attempt_shakiness=?, first_attempt_self_solved=?,
                        out_of_rotation=?, original_due_date=?,
                        updated_at=?, device_id=?, is_deleted=?
                    WHERE id=?
                    """,
                    values + (incoming_updated_at, record["device_id"], int(record["is_deleted"]), row["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO review_problems (
                        topic_id, subject_id, name, stars, description_type,
                        description_text, description_photo_path, description_link,
                        date_added, review_count, last_reviewed_at,
                        fastest_time_seconds, fastest_time_is_solved,
                        schedule_stage, next_review_date,
                        first_attempt_seconds, first_attempt_shakiness, first_attempt_self_solved,
                        out_of_rotation, original_due_date,
                        sync_id, updated_at, device_id, is_deleted
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    values + (record["sync_id"], incoming_updated_at, record["device_id"], int(record["is_deleted"])),
                )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


def _apply_review_sessions(conn, records):
    applied = skipped = failed = 0
    for record in records:
        ctx = _log_record_failure(record)
        with ctx:
            data = record["data"]
            problem_row = conn.execute(
                "SELECT id FROM review_problems WHERE sync_id = ? AND is_deleted = 0", (data.get("problemSyncId"),)
            ).fetchone()
            if not problem_row:
                logger.warning(
                    "sync_client: skipping pulled review_session %s -- parent problem not found locally", record["sync_id"]
                )
                skipped += 1
                continue
            incoming_updated_at = _from_wire_ts(record["updated_at"])
            row = conn.execute("SELECT id, updated_at FROM review_sessions WHERE sync_id = ?", (record["sync_id"],)).fetchone()
            if row and row["updated_at"] and not _is_newer(incoming_updated_at, row["updated_at"]):
                skipped += 1
                continue
            values = (
                problem_row["id"], data["startedAt"], data["finishedAt"], data["durationSeconds"],
                data.get("selfSolved"), data.get("shakiness"),
            )
            if row:
                conn.execute(
                    "UPDATE review_sessions SET problem_id=?, started_at=?, finished_at=?, duration_seconds=?, "
                    "self_solved=?, shakiness=?, updated_at=?, device_id=?, is_deleted=? WHERE id=?",
                    values + (incoming_updated_at, record["device_id"], int(record["is_deleted"]), row["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO review_sessions "
                    "(problem_id, started_at, finished_at, duration_seconds, self_solved, shakiness, "
                    " sync_id, updated_at, device_id, is_deleted) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    values + (record["sync_id"], incoming_updated_at, record["device_id"], int(record["is_deleted"])),
                )
            applied += 1
        if ctx.failed:
            failed += 1
    if applied:
        conn.commit()
    return applied, skipped, failed


def _apply_calendar_records(by_table):
    with calendar_store._lock:
        review_store._get_conn()
        conn = calendar_store._get_conn()
        applied = skipped = failed = 0
        # Parent-before-child, mirroring the gather order.
        for table_name, apply_fn in (
            ("events", _apply_events),
            ("reminders", _apply_reminders),
            ("focus_profiles", _apply_focus_profiles),
            ("review_topics", _apply_review_topics),
            ("review_subjects", _apply_review_subjects),
            ("review_problems", _apply_review_problems),
            ("review_sessions", _apply_review_sessions),
        ):
            a, s, f = apply_fn(conn, by_table.get(table_name, []))
            applied += a
            skipped += s
            failed += f
        return applied, skipped, failed


def _apply_all(pulled_records):
    """Applies every pulled record. A single malformed/incomplete record
    (e.g. leftover manual-test data missing a required field) is caught
    and logged by _log_record_failure inside each per-table apply
    function and counted in `failed` -- it does not stop the rest of the
    batch from applying."""
    by_table = {}
    for record in pulled_records:
        by_table.setdefault(record["table_name"], []).append(record)

    applied = skipped = failed = 0
    a, s, f = _apply_tasks(by_table.get("tasks", []))
    applied += a
    skipped += s
    failed += f
    a, s, f = _apply_board(by_table.get("board", []))
    applied += a
    skipped += s
    failed += f
    a, s, f = _apply_devices(by_table.get("devices", []))
    applied += a
    skipped += s
    failed += f
    a, s, f = _apply_score(by_table.get("score", []))
    applied += a
    skipped += s
    failed += f
    a, s, f = _apply_calendar_records(by_table)
    applied += a
    skipped += s
    failed += f
    return applied, skipped, failed


# --- the public entry point ---

RECONCILE_EVERY_SECONDS = 3600
_RECONCILE_TABLES = ("review_problems", "review_sessions")


def _review_progress(review_count, last_reviewed_at):
    """How far along a problem's review history is: more reviews, then a later one."""
    return (int(review_count or 0), str(last_reviewed_at or "")[:26])


def reconcile_reviews():
    """Self-heal for review data that stopped matching the cloud.

    The normal push only sends rows changed since the last sync's watermark, so a review
    whose push was dropped once (a failed request, the server keeping a row it thought
    newer) is never sent again, and the two computers stay different for good. This reads
    the cloud's problems and sessions in full and compares:
      * a problem this computer is further along on (more reviews, or a later one) is
        marked changed now, so the next push sends it
      * a problem the cloud is further along on is brought here
      * a problem or session the cloud has never seen is marked changed too
    Returns how many rows it queued for push or pulled in (0 = already matching). Never
    raises.
    """
    if not auth_manager.is_logged_in():
        return 0
    token = auth_manager.get_access_token()
    if not token:
        return 0
    try:
        with httpx.Client(timeout=30.0) as client:
            sync_cloud.ensure_ready(client, token)
            records, _ = sync_cloud.pull(client, token, None, tables=_RECONCILE_TABLES)
    except Exception:
        logger.warning("sync_client.reconcile_reviews: could not read the cloud", exc_info=True)
        return 0
    return _reconcile_with(records)


def _reconcile_with(records):
    cloud_problems = {r["sync_id"]: r for r in records if r["table_name"] == "review_problems" and not r["is_deleted"]}
    cloud_sessions = {r["sync_id"] for r in records if r["table_name"] == "review_sessions"}
    me = device_id.get_device_id()
    now = datetime.now().isoformat()
    changed = 0
    try:
        with calendar_store._lock:
            review_store._get_conn()
            conn = calendar_store._get_conn()
            for row in conn.execute(
                "SELECT * FROM review_problems WHERE is_deleted = 0 AND sync_id IS NOT NULL"
            ).fetchall():
                cloud = cloud_problems.get(row["sync_id"])
                if cloud is None:
                    conn.execute("UPDATE review_problems SET updated_at = ?, device_id = ? WHERE id = ?", (now, me, row["id"]))
                    changed += 1
                    continue
                data = cloud["data"]
                here = _review_progress(row["review_count"], row["last_reviewed_at"])
                there = _review_progress(data.get("reviewCount"), data.get("lastReviewedAt"))
                if here > there:
                    conn.execute("UPDATE review_problems SET updated_at = ?, device_id = ? WHERE id = ?", (now, me, row["id"]))
                    changed += 1
                elif there > here:
                    conn.execute(
                        "UPDATE review_problems SET review_count = ?, last_reviewed_at = ?, fastest_time_seconds = ?, "
                        "fastest_time_is_solved = ?, schedule_stage = ?, next_review_date = ?, updated_at = ?, device_id = ? "
                        "WHERE id = ?",
                        (
                            data.get("reviewCount"), data.get("lastReviewedAt"), data.get("fastestTimeSeconds"),
                            data.get("fastestTimeIsSolved"), data.get("scheduleStage"), data.get("nextReviewDate"),
                            _from_wire_ts(cloud["updated_at"]), cloud["device_id"], row["id"],
                        ),
                    )
                    changed += 1
            for row in conn.execute(
                "SELECT id, sync_id FROM review_sessions WHERE is_deleted = 0 AND sync_id IS NOT NULL"
            ).fetchall():
                if row["sync_id"] not in cloud_sessions:
                    conn.execute("UPDATE review_sessions SET updated_at = ?, device_id = ? WHERE id = ?", (now, me, row["id"]))
                    changed += 1
            conn.commit()
    except Exception:
        logger.warning("sync_client.reconcile_reviews: could not compare", exc_info=True)
        return 0
    if changed:
        logger.warning("sync_client.reconcile_reviews: %s review rows were out of step with the cloud", changed)
    return changed


_pulled_listeners = []


def add_pulled_listener(listener):
    """listener(tables) is called after a pull applied records from another
    computer; `tables` is the set of table names in that pull. Runs on the
    sync thread, so a UI listener must marshal itself to the GUI thread."""
    _pulled_listeners.append(listener)


# The timer, push-on-change and the Sync button can all ask at once. Two passes together wrote the same
# temporary cursor file (one then failed with FileNotFoundError), so they take turns.
_sync_lock = threading.Lock()


def sync_now():
    """Never raises. Returns a SyncResult describing what happened."""
    with _sync_lock:
        return _sync_now_locked()


def _sync_now_locked():
    if not auth_manager.is_logged_in():
        return SyncResult(success=False, pushed=0, pulled=0, skipped=0, error="Not logged in.", not_logged_in=True)

    token = auth_manager.get_access_token()
    if not token:
        return SyncResult(success=False, pushed=0, pulled=0, skipped=0, error="Not logged in.", not_logged_in=True)

    user = auth_manager.get_current_user()
    if not user or not _check_sync_owner(user["id"]):
        return SyncResult(
            success=False, pushed=0, pulled=0, skipped=0,
            error="This device's local data belongs to a different account. Sign back in to that account.",
        )

    # The next push sends what was stamped after this. Some stores stamp with this computer's clock and others
    # with the cloud's, so take the earlier of the two, less a second for the offset's own jitter. Sending a
    # record twice is harmless; skipping one loses the edit.
    sync_start_wire = (min(datetime.now(timezone.utc), server_clock.now_utc()) - timedelta(seconds=1)).isoformat()
    last_sync_wire = _load_last_sync()
    cutoff_local = _from_wire_ts(last_sync_wire)

    try:
        push_records = _gather_all(cutoff_local)
    except Exception:
        calendar_logger.exception("sync_client.sync_now: failed gathering local changes")
        return SyncResult(success=False, pushed=0, pulled=0, skipped=0, error="Sync failed while reading local data.")

    cursor = None if _first_score_pull() else _load_pull_cursor()
    pushed = skipped_push = 0
    refreshed = False
    while True:
        try:
            with httpx.Client(timeout=20.0) as client:
                # Photos first, so no device ever sees a record whose photo
                # hasn't been uploaded yet.
                sync_cloud.ensure_ready(client, token)
                sync_photos.upload_missing(client, token, user["id"])
                pushed, skipped_push = sync_cloud.push(client, token, user["id"], push_records)
                pulled_records, new_cursor = sync_cloud.pull(
                    client, token, cursor, exclude=sync_cloud.FAST_LANE_TABLES
                )
            break
        except sync_cloud.NotConfigured:
            return SyncResult(
                success=False, pushed=0, pulled=0, skipped=0,
                error="Sync isn't set up on this install (missing Supabase settings).",
            )
        except httpx.HTTPStatusError as exc:
            # An expired access token (Supabase's default lifetime is 1h) is
            # answered with 401 -- refresh once from the stored refresh token
            # and retry, instead of failing every sync until the app restarts.
            if exc.response.status_code == 401 and not refreshed:
                refreshed = True
                if auth_manager.refresh_access_token():
                    token = auth_manager.get_access_token()
                    if token:
                        continue
            logger.warning("sync_client.sync_now: cloud rejected the request: %s %s", exc, exc.response.text[:300])
            if exc.response.status_code in (400, 404) and (
                "server_updated_at" in exc.response.text or "sync_records" in exc.response.text
            ):
                return SyncResult(
                    success=False, pushed=0, pulled=0, skipped=0,
                    error="The cloud database needs its one-time setup (run schema.sql, then "
                          "sync_server/migrations/001_direct_sync.sql, in the Supabase SQL editor).",
                )
            return SyncResult(success=False, pushed=0, pulled=0, skipped=0, error="Couldn't reach the sync service.")
        except httpx.HTTPError as exc:
            logger.warning("sync_client.sync_now: couldn't reach Supabase: %s", exc)
            return SyncResult(success=False, pushed=0, pulled=0, skipped=0, error="Couldn't reach the sync service.")

    multi_device.note_records(pulled_records)
    try:
        pulled, skipped_pull, failed = _apply_all(pulled_records)
    except Exception:
        # _log_record_failure already contains any single bad record's
        # damage -- reaching here means something broke outside that
        # per-record handling (e.g. the calendar.db connection itself).
        calendar_logger.exception("sync_client.sync_now: failed applying pulled changes")
        return SyncResult(
            success=False, pushed=pushed, pulled=0, skipped=skipped_push,
            error="Sync failed while applying incoming changes.",
        )

    _save_last_sync(sync_start_wire)
    if new_cursor:
        _save_pull_cursor(new_cursor)
    if pulled:
        tables = {r.get("table_name") for r in pulled_records}
        for listener in list(_pulled_listeners):
            try:
                listener(tables)
            except Exception:
                logger.warning("sync_client: pulled listener failed", exc_info=True)
    try:
        with httpx.Client(timeout=20.0) as client:
            sync_photos.download_missing(client, token, user["id"])
    except Exception:
        logger.warning("sync_client.sync_now: photo download pass failed", exc_info=True)
    return SyncResult(
        success=True, pushed=pushed, pulled=pulled, skipped=skipped_push + skipped_pull, error=None, failed=failed,
    )
