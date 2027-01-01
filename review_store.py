"""SQLite-backed store for the Review tab's spaced-repetition problem
tracker: topics (the chrome-style tabs), subjects (color-coded tags within a
topic), problems, and logged review sessions.

Shares calendar_store.py's single sqlite3 connection to calendar.db instead
of opening a second connection of its own -- same file, same WAL mode,
same "one module-level connection reused everywhere" pattern the rest of
this app's storage already follows. Every write is wrapped in try/except and
logged, matching calendar_store.py's crash-must-never-propagate policy.

The interval math itself lives in review_scheduler.py (kept import-free of
sqlite/Flask/PySide6 so it's separately unit-testable); this module just
calls it and persists the result.
"""
import math
import json
import os
import sqlite3
import threading
import uuid
from datetime import date, datetime, timedelta

import calendar_store
import device_id
import review_scheduler
import server_clock
import state_events
import sync_trigger
from calendar_log import logger
import paths

PHOTOS_DIR = paths.private_path("data", "review_photos")
ACTIVE_SESSION_PATH = paths.private_path("data", "active_review.json")


# The same lock calendar_store.py serializes its own writes through, not a
# separate one -- both modules share calendar_store's single sqlite3
# connection (check_same_thread=False), which is reused across the GUI
# thread, the background scheduler thread, and Flask's worker threads. A
# lock of review_store's own would only serialize review_* writes against
# each other, not against a concurrent calendar_store write landing on the
# same connection at the same time.
_lock = calendar_store._lock
_schema_ready = False

# Review sessions in progress (Start clicked, Finish not yet) -- not a sqlite
# table (review_sessions only ever gets a row once a session actually
# completes), but persisted to ACTIVE_SESSION_PATH (see
# _save_active_sessions/_load_active_sessions) so it survives an app
# restart. This used to be deliberately in-memory-only, on the reasoning
# that an abandoned start should just vanish with the process rather than
# need its own reconciliation story -- but that meant closing (or a crash
# restarting) the desktop app while a review was running alongside a
# completely unrelated session (the common case: review_tab.py's
# `not session_manager.is_active()` guard means only a review with nothing
# else running gets its own session_manager session, which DOES survive a
# restart) silently discarded a real, sometimes long-running, in-progress
# review with zero warning. Persisting just enough here (token, problem_id,
# started_at) lets qt_ui/review_tab.py's _resume_if_active() rebuild the
# banner across a restart the same way it already did for the
# session-manager-backed case.
_active_sessions = {}
_active_sessions_loaded = False

# Reviews set aside while another one is being timed (qt_ui/review_tab.py's
# collapsed "paused" rows): paused, local to this computer, never shared. They
# live apart from _active_sessions on purpose -- everything in sync_live treats
# that dict as THE one running review (get/export/apply_remote_review, the
# ended-token bookkeeping), so a parked entry in it would be exported as the
# running review or wiped by an incoming one. Persisted next to
# ACTIVE_SESSION_PATH (parked_reviews.json) so a restart keeps them.
_parked_reviews = {}
_parked_loaded = False

# Sharing the running review with another computer (see sync_live.py): when it
# last changed here (cloud time, see server_clock), which review ended most
# recently here (a shared "nothing running" only ends a review it names), and
# who to tell about a local change.
_review_stamp = None
_ended_token = None
_last_saved_tokens = set()
_change_listeners = []
_SYNC_KEY = "__sync__"


def add_change_listener(listener):
    _change_listeners.append(listener)


def _ensure_active_sessions_loaded():
    # Lazy, not a bare module-level read at import time -- this module is
    # imported by the test suite too, and an eager read at import would run
    # before isolate_review_db's fixture ever gets a chance to redirect
    # ACTIVE_SESSION_PATH, risking a real on-disk file being read during a
    # test run (see device_id.py's get_device_id() for the same lazy-load
    # pattern, for the same reason).
    #
    # Guarded by _lock like every other _active_sessions access below --
    # two threads racing this check-then-set on first use could otherwise
    # both pass the `if _active_sessions_loaded` check and one's
    # _load_active_sessions() result would stomp the other's.
    global _active_sessions_loaded
    with _lock:
        if _active_sessions_loaded:
            return
        _active_sessions_loaded = True
        _active_sessions.update(_load_active_sessions())
        _last_saved_tokens.update(_active_sessions)
        snapshot = dict(_active_sessions)

    if not snapshot:
        return
    # One-time cleanup for whatever was already sitting in
    # ACTIVE_SESSION_PATH: a build from before delete_topic() started
    # evicting active-session entries for the problems it deletes could
    # have left a stale entry on disk -- get_active_review() already treats
    # that as "nothing active" (its own get_problem() lookup comes back
    # None), but start_review()'s one-review-at-a-time guard would
    # otherwise be permanently stuck refusing every future start with no
    # way for the UI to clear it. Done exactly once, right here, rather
    # than on every start_review() call -- review_problems.id is a plain
    # SQLite INTEGER PRIMARY KEY (not AUTOINCREMENT), so a deleted
    # problem's id can be reused by a later, unrelated problem, and
    # checking "does get_problem(entry['problem_id']) exist" at some
    # arbitrary later point could then find that unrelated problem and
    # wrongly conclude the stale entry isn't stale. Called outside `with
    # _lock:` -- get_problem() takes _lock itself, and _lock is a plain,
    # non-reentrant threading.Lock.
    dead_tokens = [
        token for token, entry in snapshot.items() if get_problem(entry["problem_id"]) is None
    ]
    if not dead_tokens:
        return
    with _lock:
        changed = False
        for token in dead_tokens:
            if _active_sessions.pop(token, None) is not None:
                changed = True
        if changed:
            _save_active_sessions()


def _parked_path():
    return os.path.join(os.path.dirname(ACTIVE_SESSION_PATH), "parked_reviews.json")


def _ensure_parked_loaded():
    global _parked_loaded
    with _lock:
        if _parked_loaded:
            return
        _parked_loaded = True
        try:
            with open(_parked_path(), "r", encoding="utf-8") as f:
                raw = json.load(f)
            for token, entry in raw.items():
                _parked_reviews[token] = {
                    "problem_id": entry["problem_id"],
                    "started_at": datetime.fromisoformat(entry["started_at"]),
                    "accumulated_seconds": entry.get("accumulated_seconds", 0),
                    "resumed_at": None,
                    "auto_paused": False,
                }
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, AttributeError):
            logger.exception("review_store._ensure_parked_loaded failed")


def _save_parked():
    """Must be called with _lock held."""
    state_events.bump()
    try:
        os.makedirs(os.path.dirname(_parked_path()), exist_ok=True)
        tmp_path = _parked_path() + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump({
                token: {
                    "problem_id": entry["problem_id"],
                    "started_at": entry["started_at"].isoformat(),
                    "accumulated_seconds": entry.get("accumulated_seconds", 0),
                }
                for token, entry in _parked_reviews.items()
            }, f)
        os.replace(tmp_path, _parked_path())
    except OSError:
        logger.exception("review_store._save_parked failed")


def _save_active_sessions(stamp=True, at_least=None):
    """`stamp` marks this as a change made here (the default); a review copied
    in from another computer passes stamp=False so it is not pushed straight
    back.

    Must be called with _lock already held, matching
    _elapsed_seconds_locked()'s naming convention below -- it iterates
    _active_sessions.items() directly with no defensive copy, so a
    concurrent mutation during that iteration (from another thread that
    didn't take the lock) would risk a `RuntimeError: dictionary changed
    size during iteration` or a torn read of an in-progress pause/resume."""
    global _review_stamp, _ended_token, _last_saved_tokens
    state_events.bump()
    if stamp:
        gone = _last_saved_tokens - set(_active_sessions)
        if gone:
            _ended_token = sorted(gone)[0]
        _review_stamp = server_clock.next_stamp(at_least)
    _last_saved_tokens = set(_active_sessions)
    try:
        os.makedirs(os.path.dirname(ACTIVE_SESSION_PATH), exist_ok=True)
        serializable = {
            token: {
                "problem_id": entry["problem_id"],
                "started_at": entry["started_at"].isoformat(),
                "accumulated_seconds": entry.get("accumulated_seconds", 0),
                "resumed_at": entry["resumed_at"].isoformat() if entry.get("resumed_at") else None,
                "auto_paused": entry.get("auto_paused", False),
            }
            for token, entry in _active_sessions.items()
        }
        serializable[_SYNC_KEY] = {"stamp": _review_stamp, "endedToken": _ended_token}
        tmp_path = ACTIVE_SESSION_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(serializable, f)
        os.replace(tmp_path, ACTIVE_SESSION_PATH)
    except OSError:
        logger.exception("review_store._save_active_sessions failed")
    if stamp:
        for listener in list(_change_listeners):
            try:
                listener()
            except Exception:
                pass


def _load_active_sessions():
    if not os.path.exists(ACTIVE_SESSION_PATH):
        return {}
    try:
        with open(ACTIVE_SESSION_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        result = {}
        global _review_stamp, _ended_token
        meta = raw.get(_SYNC_KEY)
        if isinstance(meta, dict):
            _review_stamp = meta.get("stamp")
            _ended_token = meta.get("endedToken")
        for token, entry in raw.items():
            if token == _SYNC_KEY:
                continue
            started_at = datetime.fromisoformat(entry["started_at"])
            # .get() with defaults -- a file written before pause tracking
            # was added only has problem_id/started_at; treat it as
            # "running, never paused" rather than failing to load at all.
            resumed_at = entry.get("resumed_at", entry["started_at"])
            result[token] = {
                "problem_id": entry["problem_id"],
                "started_at": started_at,
                "accumulated_seconds": entry.get("accumulated_seconds", 0),
                "resumed_at": datetime.fromisoformat(resumed_at) if resumed_at else None,
                "auto_paused": entry.get("auto_paused", False),
            }
        return result
    except (OSError, ValueError, KeyError):
        logger.exception("review_store._load_active_sessions failed")
        return {}


class DuplicateNameError(Exception):
    """Raised (not swallowed by the usual try/except-Exception-and-return-None
    pattern below) when a topic/subject/problem name collides, case-
    insensitively, with an existing one in the same scope: topics globally,
    subjects within a topic, problems within a subject. Callers -- the Qt
    dialogs -- catch this specifically to show a real message instead of the
    generic "could not save" one."""


class DuplicateColorError(Exception):
    """Raised when a subject's color collides with another subject's color,
    globally across every topic -- colors are how subjects are told apart
    at a glance (tags, calendar blocks), so two subjects sharing one
    defeats that. Callers catch this the same way as DuplicateNameError."""


def _get_conn():
    global _schema_ready
    conn = calendar_store._get_conn()
    if not _schema_ready:
        _init_schema(conn)
        _schema_ready = True
    return conn


def _init_schema(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS review_topics (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            order_index INTEGER NOT NULL,
            linked_task_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS review_subjects (
            id INTEGER PRIMARY KEY,
            topic_id INTEGER NOT NULL REFERENCES review_topics(id),
            name TEXT NOT NULL,
            color TEXT NOT NULL,
            linked_task_id TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS review_problems (
            id INTEGER PRIMARY KEY,
            topic_id INTEGER NOT NULL REFERENCES review_topics(id),
            subject_id INTEGER NOT NULL REFERENCES review_subjects(id),
            name TEXT NOT NULL,
            stars INTEGER NOT NULL CHECK(stars BETWEEN 1 AND 5),
            description_type TEXT NOT NULL CHECK(description_type IN ('text','photo','link')),
            description_text TEXT,
            description_photo_path TEXT,
            description_link TEXT,
            date_added DATE NOT NULL DEFAULT CURRENT_DATE,
            review_count INTEGER NOT NULL DEFAULT 0,
            last_reviewed_at TIMESTAMP,
            fastest_time_seconds INTEGER,
            fastest_time_is_solved INTEGER,
            schedule_stage INTEGER NOT NULL DEFAULT 0,
            next_review_date DATE NOT NULL,
            first_attempt_seconds INTEGER,
            first_attempt_shakiness INTEGER,
            first_attempt_self_solved INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS review_sessions (
            id INTEGER PRIMARY KEY,
            problem_id INTEGER NOT NULL REFERENCES review_problems(id),
            started_at TIMESTAMP NOT NULL,
            finished_at TIMESTAMP NOT NULL,
            duration_seconds INTEGER NOT NULL,
            self_solved INTEGER,
            shakiness INTEGER
        );

        CREATE INDEX IF NOT EXISTS idx_review_subjects_topic ON review_subjects(topic_id);
        CREATE INDEX IF NOT EXISTS idx_review_problems_topic ON review_problems(topic_id);
        CREATE INDEX IF NOT EXISTS idx_review_problems_next_review ON review_problems(next_review_date);
        """
    )
    conn.commit()

    # Add linked_task_id to review_subjects for DBs that predate this column.
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(review_subjects)").fetchall()}
    if "linked_task_id" not in existing_cols:
        conn.execute("ALTER TABLE review_subjects ADD COLUMN linked_task_id TEXT")
        conn.commit()

    # Add linked_task_id to review_topics for DBs that predate this column.
    topic_cols = {row[1] for row in conn.execute("PRAGMA table_info(review_topics)").fetchall()}
    if "linked_task_id" not in topic_cols:
        conn.execute("ALTER TABLE review_topics ADD COLUMN linked_task_id TEXT")
        conn.commit()

    # Add first_attempt_* columns to review_problems for DBs that predate them
    # ("Start First Attempt" from the Add Problem dialog).
    problem_cols = {row[1] for row in conn.execute("PRAGMA table_info(review_problems)").fetchall()}
    for col in ("first_attempt_seconds", "first_attempt_shakiness", "first_attempt_self_solved", "fastest_time_is_solved"):
        if col not in problem_cols:
            conn.execute(f"ALTER TABLE review_problems ADD COLUMN {col} INTEGER")
            conn.commit()
            if col == "fastest_time_is_solved":
                # Backfill: before this column existed, fastest_time_seconds
                # was only ever set on a genuine solve (checked-answer
                # attempts never touched it), so every pre-existing row with
                # a fastest time on record is a real solve, not an estimate
                # -- without this they'd wrongly show the "(A)" marker.
                conn.execute(
                    "UPDATE review_problems SET fastest_time_is_solved = 1 "
                    "WHERE fastest_time_seconds IS NOT NULL AND fastest_time_is_solved IS NULL"
                )
                conn.commit()

    # Out of rotation (set a problem aside at no cost) and the date a moved review was first due.
    problem_cols = {row[1] for row in conn.execute("PRAGMA table_info(review_problems)").fetchall()}
    if "out_of_rotation" not in problem_cols:
        conn.execute("ALTER TABLE review_problems ADD COLUMN out_of_rotation INTEGER NOT NULL DEFAULT 0")
        conn.commit()
    if "original_due_date" not in problem_cols:
        conn.execute("ALTER TABLE review_problems ADD COLUMN original_due_date DATE")
        conn.commit()

    # Add self_solved/shakiness to review_sessions for DBs that predate them
    # -- every logged review's full outcome, not just its duration.
    session_cols = {row[1] for row in conn.execute("PRAGMA table_info(review_sessions)").fetchall()}
    for col in ("self_solved", "shakiness"):
        if col not in session_cols:
            conn.execute(f"ALTER TABLE review_sessions ADD COLUMN {col} INTEGER")
            conn.commit()

    # Sync scaffolding (multi-device sync, Phase 2 of that work): every
    # review_* table gets sync_id/updated_at/device_id/is_deleted.
    #
    # sync_id exists ONLY because these four tables use INTEGER PRIMARY KEY
    # (plain autoincrement) -- two devices would independently mint
    # id=1, id=2, ... and collide the instant a sync merges rows from both.
    # calendar.db's other tables (events/reminders/focus_profiles) already
    # use a TEXT uuid4().hex primary key, which is already
    # globally-unique-enough to sync on directly, so they get no sync_id of
    # their own -- see calendar_store._init_schema()'s sync-columns block.
    #
    # sync_id is sync-only: nothing outside the sync module (still to be
    # built) should ever read or write it. Every other existing
    # relationship/reference/route/UI in this codebase keeps using the
    # original integer id exactly as before -- this column rides alongside
    # it, not in place of it.
    _add_sync_columns(conn, "review_topics", backfill_updated_at_from="created_at")
    _add_sync_columns(conn, "review_subjects", backfill_updated_at_from="created_at")
    _add_sync_columns(conn, "review_problems", backfill_updated_at_from="created_at")
    _add_sync_columns(conn, "review_sessions", backfill_updated_at_from="finished_at")


def _add_sync_columns(conn, table, backfill_updated_at_from):
    """Adds sync_id/updated_at/device_id/is_deleted to `table` if they don't
    already exist, then backfills every pre-existing row: sync_id gets a
    fresh uuid4().hex each (can't be done in the ALTER TABLE itself --
    SQLite has no per-row default expression), updated_at is backfilled
    from `backfill_updated_at_from` (the closest existing "when was this
    row last touched" column this table already has -- our best guess
    for rows that predate sync tracking, not a real modification history).
    device_id and is_deleted are left at NULL/0 for existing rows -- they
    were never written by any known device and were never deleted.

    Schema-only, for pre-existing rows: every create/update write path
    elsewhere in this module (create_topic, create_subject, create_problem,
    rename_topic, update_topic_link, update_subject_link, update_problem,
    _apply_review_outcome) populates sync_id/updated_at/device_id itself
    going forward. delete_topic still hard-deletes (DELETE, not a
    tombstone) -- deletions on these four tables can't propagate through
    sync yet, matching how focus_profiles' hard-delete-on-disable was left
    out of scope in Phase 3."""
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if "sync_id" in cols:
        return

    conn.execute(f"ALTER TABLE {table} ADD COLUMN sync_id TEXT")
    conn.execute(f"ALTER TABLE {table} ADD COLUMN updated_at TIMESTAMP")
    conn.execute(f"ALTER TABLE {table} ADD COLUMN device_id TEXT")
    conn.execute(f"ALTER TABLE {table} ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0")
    conn.commit()

    rows = conn.execute(f"SELECT id, {backfill_updated_at_from} AS ts FROM {table}").fetchall()
    for row in rows:
        conn.execute(
            f"UPDATE {table} SET sync_id = ?, updated_at = ? WHERE id = ?",
            (uuid.uuid4().hex, row["ts"] or datetime.now().isoformat(), row["id"]),
        )
    conn.commit()

    # Only safe to enforce uniqueness once every row actually has a value --
    # attempted before the backfill loop above, a table with more than one
    # pre-existing row would have every sync_id sitting NULL at once, and
    # while SQLite itself allows multiple NULLs in a UNIQUE column, it's
    # simpler and less surprising to just never have a transient NULL state
    # under a unique index at all.
    conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{table}_sync_id ON {table}(sync_id)")
    conn.commit()


def _row_to_topic(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "orderIndex": row["order_index"],
        "linkedTaskId": row["linked_task_id"],
    }


def _row_to_subject(row):
    return {
        "id": row["id"],
        "topicId": row["topic_id"],
        "name": row["name"],
        "color": row["color"],
        "linkedTaskId": row["linked_task_id"],
    }


def _row_to_problem(row):
    return {
        "id": row["id"],
        "topicId": row["topic_id"],
        "subjectId": row["subject_id"],
        "subjectName": row["subject_name"],
        "subjectColor": row["subject_color"],
        "name": row["name"],
        "stars": row["stars"],
        "descriptionType": row["description_type"],
        "descriptionText": row["description_text"],
        "descriptionPhotoPath": row["description_photo_path"],
        "descriptionLink": row["description_link"],
        "dateAdded": row["date_added"],
        "reviewCount": row["review_count"],
        "lastReviewedAt": row["last_reviewed_at"],
        "fastestTimeSeconds": row["fastest_time_seconds"],
        "fastestTimeIsSolved": bool(row["fastest_time_is_solved"]) if row["fastest_time_is_solved"] is not None else None,
        "scheduleStage": row["schedule_stage"],
        "nextReviewDate": row["next_review_date"],
        "outOfRotation": bool(row["out_of_rotation"]),
        "originalDueDate": row["original_due_date"],
        "firstAttemptSeconds": row["first_attempt_seconds"],
        "firstAttemptShakiness": row["first_attempt_shakiness"],
        "firstAttemptSelfSolved": bool(row["first_attempt_self_solved"]) if row["first_attempt_self_solved"] is not None else None,
    }


_PROBLEM_SELECT = """
    SELECT p.*, s.name AS subject_name, s.color AS subject_color
    FROM review_problems p
    JOIN review_subjects s ON s.id = p.subject_id
"""


def list_photo_paths():
    """Stored photo paths of every live problem -- sync_photos uses this to
    find photos that arrived from another device but aren't on disk yet."""
    with _lock:
        conn = _get_conn()
        return [
            row[0] for row in conn.execute(
                "SELECT description_photo_path FROM review_problems "
                "WHERE is_deleted = 0 AND description_photo_path IS NOT NULL"
            ).fetchall()
        ]


def list_topics():
    with _lock:
        try:
            conn = _get_conn()
            rows = conn.execute(
                "SELECT * FROM review_topics WHERE is_deleted = 0 ORDER BY order_index, id"
            ).fetchall()
            return [_row_to_topic(r) for r in rows]
        except Exception:
            logger.exception("review_store.list_topics failed")
            return []


def create_topic(name):
    with _lock:
        try:
            conn = _get_conn()
            if conn.execute(
                "SELECT id FROM review_topics WHERE is_deleted = 0 AND LOWER(name) = LOWER(?)", (name,)
            ).fetchone():
                raise DuplicateNameError(f'A topic named "{name}" already exists.')
            max_order = conn.execute(
                "SELECT COALESCE(MAX(order_index), -1) AS m FROM review_topics WHERE is_deleted = 0"
            ).fetchone()["m"]
            cur = conn.execute(
                "INSERT INTO review_topics (name, order_index, sync_id, updated_at, device_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, max_order + 1, uuid.uuid4().hex, datetime.now().isoformat(), device_id.get_device_id()),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM review_topics WHERE id = ?", (cur.lastrowid,)).fetchone()
        except DuplicateNameError:
            raise
        except Exception:
            logger.exception("review_store.create_topic failed for %s", name)
            return None
    sync_trigger.note_change()
    return _row_to_topic(row)


def get_topic(topic_id):
    with _lock:
        try:
            conn = _get_conn()
            row = conn.execute(
                "SELECT * FROM review_topics WHERE id = ? AND is_deleted = 0", (topic_id,)
            ).fetchone()
            return _row_to_topic(row) if row else None
        except Exception:
            logger.exception("review_store.get_topic failed for %s", topic_id)
            return None


def update_topic_link(topic_id, task_id):
    """Links or unlinks a topic tab to a task (task_id=None removes the link)."""
    with _lock:
        try:
            conn = _get_conn()
            conn.execute(
                "UPDATE review_topics SET linked_task_id = ?, updated_at = ?, device_id = ? WHERE id = ?",
                (task_id, datetime.now().isoformat(), device_id.get_device_id(), topic_id),
            )
            conn.commit()
        except Exception:
            logger.exception("review_store.update_topic_link failed for topic %s", topic_id)
            return
    sync_trigger.note_change()


def rename_topic(topic_id, name):
    with _lock:
        try:
            conn = _get_conn()
            if conn.execute(
                "SELECT id FROM review_topics WHERE is_deleted = 0 AND LOWER(name) = LOWER(?) AND id != ?",
                (name, topic_id),
            ).fetchone():
                raise DuplicateNameError(f'A topic named "{name}" already exists.')
            conn.execute(
                "UPDATE review_topics SET name = ?, updated_at = ?, device_id = ? WHERE id = ?",
                (name, datetime.now().isoformat(), device_id.get_device_id(), topic_id),
            )
            conn.commit()
        except DuplicateNameError:
            raise
        except Exception:
            logger.exception("review_store.rename_topic failed for %s", topic_id)
            return
    sync_trigger.note_change()


def delete_topic(topic_id):
    """Deletes a topic and all its subjects and problems.

    Also evicts any review_store._active_sessions entry for one of those
    problems -- see start_review()'s docstring on its one-review-at-a-time
    guard. Without this, a review still "in progress" on a problem whose
    topic gets deleted out from under it would leave a stale entry that
    nothing else ever clears, permanently blocking every future
    start_review() call. Done inside the same `with _lock:` this function
    already takes for its own DB writes -- _lock is the one object shared
    by every _active_sessions access in this module too (see its
    definition above), so this is a single critical section, not a nested
    lock acquisition."""
    _ensure_active_sessions_loaded()
    with _lock:
        try:
            conn = _get_conn()
            problem_ids = {
                row[0]
                for row in conn.execute(
                    "SELECT id FROM review_problems WHERE topic_id = ?", (topic_id,)
                ).fetchall()
            }
            conn.execute(
                "DELETE FROM review_sessions WHERE problem_id IN "
                "(SELECT id FROM review_problems WHERE topic_id = ?)",
                (topic_id,),
            )
            conn.execute("DELETE FROM review_problems WHERE topic_id = ?", (topic_id,))
            conn.execute("DELETE FROM review_subjects WHERE topic_id = ?", (topic_id,))
            # Tombstone instead of DELETE so the deletion can propagate through
            # sync (sync_client gathers the is_deleted row and pushes it; the
            # receiving device cascades the children away).
            conn.execute(
                "UPDATE review_topics SET is_deleted = 1, updated_at = ?, device_id = ? WHERE id = ?",
                (datetime.now().isoformat(), device_id.get_device_id(), topic_id),
            )
            conn.commit()

            if problem_ids:
                dead_tokens = [
                    token for token, entry in _active_sessions.items()
                    if entry["problem_id"] in problem_ids
                ]
                for token in dead_tokens:
                    _active_sessions.pop(token, None)
                if dead_tokens:
                    _save_active_sessions()
                dead_parked = [
                    token for token, entry in _parked_reviews.items()
                    if entry["problem_id"] in problem_ids
                ]
                for token in dead_parked:
                    _parked_reviews.pop(token, None)
                if dead_parked:
                    _save_parked()
        except Exception:
            logger.exception("review_store.delete_topic failed for %s", topic_id)
            return
    sync_trigger.note_change()


def list_subjects(topic_id):
    with _lock:
        try:
            conn = _get_conn()
            rows = conn.execute(
                "SELECT * FROM review_subjects WHERE topic_id = ? AND is_deleted = 0 ORDER BY name", (topic_id,)
            ).fetchall()
            return [_row_to_subject(r) for r in rows]
        except Exception:
            logger.exception("review_store.list_subjects failed for topic %s", topic_id)
            return []


def create_subject(topic_id, name, color, linked_task_id=None):
    with _lock:
        try:
            conn = _get_conn()
            if conn.execute(
                "SELECT id FROM review_subjects WHERE is_deleted = 0 AND topic_id = ? AND LOWER(name) = LOWER(?)",
                (topic_id, name),
            ).fetchone():
                raise DuplicateNameError(f'A subject named "{name}" already exists in this topic.')
            if conn.execute(
                "SELECT id FROM review_subjects WHERE is_deleted = 0 AND LOWER(color) = LOWER(?)", (color,),
            ).fetchone():
                raise DuplicateColorError("Another subject is already using this color.")
            cur = conn.execute(
                "INSERT INTO review_subjects (topic_id, name, color, linked_task_id, sync_id, updated_at, device_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    topic_id, name, color, linked_task_id,
                    uuid.uuid4().hex, datetime.now().isoformat(), device_id.get_device_id(),
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM review_subjects WHERE id = ?", (cur.lastrowid,)).fetchone()
        except (DuplicateNameError, DuplicateColorError):
            raise
        except Exception:
            logger.exception("review_store.create_subject failed for topic %s", topic_id)
            return None
    sync_trigger.note_change()
    return _row_to_subject(row)


def _evict_reviews_of(problem_ids):
    """Drops any running or set-aside review of these problems (see delete_topic).
    Call with _lock held."""
    dead = [token for token, entry in _active_sessions.items() if entry["problem_id"] in problem_ids]
    for token in dead:
        _active_sessions.pop(token, None)
    if dead:
        _save_active_sessions()
    dead_parked = [token for token, entry in _parked_reviews.items() if entry["problem_id"] in problem_ids]
    for token in dead_parked:
        _parked_reviews.pop(token, None)
    if dead_parked:
        _save_parked()


def delete_problem(problem_id):
    """Removes one problem from every list. A tombstone, not a DELETE, so the removal
    reaches the other computers; its past review sessions stay in the log. Returns
    True if there was such a problem."""
    _ensure_active_sessions_loaded()
    with _lock:
        try:
            conn = _get_conn()
            cur = conn.execute(
                "UPDATE review_problems SET is_deleted = 1, updated_at = ?, device_id = ? "
                "WHERE id = ? AND is_deleted = 0",
                (datetime.now().isoformat(), device_id.get_device_id(), problem_id),
            )
            conn.commit()
            if not cur.rowcount:
                return False
            _evict_reviews_of({problem_id})
        except Exception:
            logger.exception("review_store.delete_problem failed for %s", problem_id)
            return False
    sync_trigger.note_change()
    return True


def delete_subject(subject_id):
    """Removes a category and every problem in it (tombstones, as delete_problem).
    Returns how many problems went with it, or None if there was no such category."""
    _ensure_active_sessions_loaded()
    with _lock:
        try:
            conn = _get_conn()
            now, dev = datetime.now().isoformat(), device_id.get_device_id()
            problem_ids = {
                row[0] for row in conn.execute(
                    "SELECT id FROM review_problems WHERE subject_id = ? AND is_deleted = 0", (subject_id,)).fetchall()
            }
            cur = conn.execute(
                "UPDATE review_subjects SET is_deleted = 1, updated_at = ?, device_id = ? "
                "WHERE id = ? AND is_deleted = 0", (now, dev, subject_id))
            if not cur.rowcount:
                return None
            conn.execute(
                "UPDATE review_problems SET is_deleted = 1, updated_at = ?, device_id = ? "
                "WHERE subject_id = ? AND is_deleted = 0", (now, dev, subject_id))
            conn.commit()
            _evict_reviews_of(problem_ids)
        except Exception:
            logger.exception("review_store.delete_subject failed for %s", subject_id)
            return None
    sync_trigger.note_change()
    return len(problem_ids)


def update_subject_link(subject_id, task_id):
    """Links or unlinks a subject to a task (task_id=None removes the link)."""
    with _lock:
        try:
            conn = _get_conn()
            conn.execute(
                "UPDATE review_subjects SET linked_task_id = ?, updated_at = ?, device_id = ? WHERE id = ?",
                (task_id, datetime.now().isoformat(), device_id.get_device_id(), subject_id),
            )
            conn.commit()
        except Exception:
            logger.exception("review_store.update_subject_link failed for subject %s", subject_id)
            return
    sync_trigger.note_change()


def list_problems(topic_id, due_only=True):
    with _lock:
        try:
            conn = _get_conn()
            where = "WHERE p.is_deleted = 0 AND p.topic_id = ?"
            params = [topic_id]
            if due_only:
                where += " AND p.out_of_rotation = 0 AND p.next_review_date <= ?"
                params.append(date.today().isoformat())
            rows = conn.execute(
                f"{_PROBLEM_SELECT} {where} ORDER BY p.next_review_date ASC, p.stars DESC",
                params,
            ).fetchall()
            return [_row_to_problem(r) for r in rows]
        except Exception:
            logger.exception("review_store.list_problems failed for topic %s", topic_id)
            return []


MAX_MOVE_DAYS = 7    # a review can be pushed at most this far past the day it first fell due


def problems_between(first, last):
    """Every live problem due on or before `last` (anything already overdue counts as `first`),
    soonest first. Problems set aside are never listed."""
    with _lock:
        try:
            conn = _get_conn()
            rows = conn.execute(
                f"{_PROBLEM_SELECT} WHERE p.is_deleted = 0 AND p.out_of_rotation = 0 AND p.next_review_date <= ? "
                "ORDER BY p.next_review_date ASC, p.stars DESC", (last.isoformat(),)).fetchall()
            return [_row_to_problem(r) for r in rows]
        except Exception:
            logger.exception("review_store.problems_between failed")
            return []


def move_cost(original_due, new_date):
    """Points a review will cost if it is done on `new_date` rather than `original_due` (never positive).
    Moving earlier, or not at all, is free; each day later costs 3, so a week costs 21 at most."""
    late = max(0, (new_date - original_due).days)
    return -min(late, MAX_MOVE_DAYS) * 3


def move_review(problem_id, new_date, today=None):
    """Moves when a review is due. Returns the updated problem, or None if it can't be moved (unknown, set
    aside, or more than MAX_MOVE_DAYS past its original due date). The first time it is pushed later its
    original due date is remembered, because that is what a late finish is judged against."""
    with _lock:
        try:
            conn = _get_conn()
            row = conn.execute(
                "SELECT next_review_date, original_due_date, out_of_rotation FROM review_problems "
                "WHERE id = ? AND is_deleted = 0", (problem_id,)).fetchone()
            if row is None or row["out_of_rotation"]:
                return None
            current = date.fromisoformat(str(row["next_review_date"])[:10])
            original = date.fromisoformat(str(row["original_due_date"])[:10]) if row["original_due_date"] else current
            if (new_date - original).days > MAX_MOVE_DAYS:
                return None
            keep = original if new_date > original else None      # back at or before its due date: nothing to remember
            conn.execute(
                "UPDATE review_problems SET next_review_date = ?, original_due_date = ?, updated_at = ?, device_id = ? WHERE id = ?",
                (new_date.isoformat(), keep.isoformat() if keep else None, datetime.now().isoformat(),
                 device_id.get_device_id(), problem_id))
            conn.commit()
        except Exception:
            logger.exception("review_store.move_review failed for %s", problem_id)
            return None
    sync_trigger.note_change()
    return get_problem(problem_id)


def shift_due_dates(days, untouched_since=None):
    """Moves every live review (overdue and upcoming alike) by `days`; the original due date moves with it, so
    nothing costs more for the gap. `untouched_since` skips problems reviewed on or after that day. Returns
    how many moved."""
    if not days:
        return 0
    delta = f"{int(days):+d} days"
    where = "is_deleted = 0 AND out_of_rotation = 0"
    params = [delta, delta, datetime.now().isoformat(), device_id.get_device_id()]
    if untouched_since is not None:
        where += " AND (last_reviewed_at IS NULL OR substr(last_reviewed_at, 1, 10) < ?)"
        params.append(untouched_since.isoformat())
    with _lock:
        try:
            conn = _get_conn()
            moved = conn.execute(
                "UPDATE review_problems SET next_review_date = date(next_review_date, ?), "
                "original_due_date = date(original_due_date, ?), updated_at = ?, device_id = ? "
                f"WHERE {where}", params).rowcount
            conn.commit()
        except Exception:
            logger.exception("review_store.shift_due_dates failed")
            return 0
    sync_trigger.note_change()
    return moved


def overdue_on(day):
    """[(problem id, due date)] of the problems that were overdue on `day`: due before it, not set aside."""
    with _lock:
        try:
            conn = _get_conn()
            rows = conn.execute(
                "SELECT id, next_review_date FROM review_problems "
                "WHERE is_deleted = 0 AND out_of_rotation = 0 AND next_review_date < ?", (day.isoformat(),)).fetchall()
            return [(r["id"], date.fromisoformat(str(r["next_review_date"])[:10])) for r in rows]
        except Exception:
            logger.exception("review_store.overdue_on failed")
            return []


def set_out_of_rotation(problem_id, out):
    """Sets a problem aside (out=True) or brings it back. Costs nothing: an aside problem is never due,
    never overdue and never scored. Coming back it is due again after its first interval from today, so
    it cannot return already overdue."""
    with _lock:
        try:
            conn = _get_conn()
            row = conn.execute("SELECT stars FROM review_problems WHERE id = ? AND is_deleted = 0", (problem_id,)).fetchone()
            if row is None:
                return None
            now, me = datetime.now().isoformat(), device_id.get_device_id()
            if out:
                conn.execute(
                    "UPDATE review_problems SET out_of_rotation = 1, original_due_date = NULL, updated_at = ?, device_id = ? WHERE id = ?",
                    (now, me, problem_id))
            else:
                nxt = review_scheduler.today() + timedelta(days=review_scheduler.compute_next_interval(0, row["stars"]))
                conn.execute(
                    "UPDATE review_problems SET out_of_rotation = 0, schedule_stage = 0, next_review_date = ?, "
                    "original_due_date = NULL, updated_at = ?, device_id = ? WHERE id = ?",
                    (nxt.isoformat(), now, me, problem_id))
            conn.commit()
        except Exception:
            logger.exception("review_store.set_out_of_rotation failed for %s", problem_id)
            return None
    sync_trigger.note_change()
    return get_problem(problem_id)


def get_problem(problem_id):
    with _lock:
        try:
            conn = _get_conn()
            row = conn.execute(f"{_PROBLEM_SELECT} WHERE p.id = ? AND p.is_deleted = 0", (problem_id,)).fetchone()
            return _row_to_problem(row) if row else None
        except Exception:
            logger.exception("review_store.get_problem failed for %s", problem_id)
            return None


# Matches the picker's own filter (qt_ui/board_tab.py and review_tab.py's
# QFileDialog: "Images (*.png *.jpg *.jpeg *.gif *.bmp)") -- a red-team pass
# found an uploaded filename's extension was used as-is with no allowlist,
# letting an uploaded "photo" pick an arbitrary saved extension (.exe,
# .html, ...) for bytes that are otherwise completely attacker-controlled.
# Nothing currently serves or executes files out of PHOTOS_DIR, so this was
# low-severity, but there's no reason the saved extension should ever be
# anything but an actual image type.
_ALLOWED_PHOTO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".bmp"}


def save_photo_bytes(data, original_filename):
    """Copies an uploaded image's bytes into PHOTOS_DIR under a generated
    name, so the DB never depends on wherever the user originally picked the
    file from. Returns the saved file's absolute path."""
    os.makedirs(PHOTOS_DIR, exist_ok=True)
    ext = os.path.splitext(original_filename or "")[1].lower()
    if ext not in _ALLOWED_PHOTO_EXTENSIONS:
        ext = ".png"
    filename = f"{uuid.uuid4().hex}{ext}"
    path = os.path.join(PHOTOS_DIR, filename)
    with open(path, "wb") as f:
        f.write(data)
    return path


def create_problem(
    topic_id, subject_id, name, stars, description_type,
    description_text=None, description_link=None,
    photo_bytes=None, photo_filename=None,
):
    if description_type not in ("text", "photo", "link"):
        return None
    # schedule_new_problem() indexes STAR_MULTIPLIERS[stars] directly -- an
    # invalid stars value (0, 6, None, ...) raised an unhandled KeyError here
    # instead of the same clean "reject the input" every other invalid field
    # on this call gets, and it did so before the DB's own
    # CHECK(stars BETWEEN 1 AND 5) ever got a chance to reject it.
    if not isinstance(stars, int) or isinstance(stars, bool) or not (1 <= stars <= 5):
        return None
    photo_path = None
    if description_type == "photo" and photo_bytes is not None:
        photo_path = save_photo_bytes(photo_bytes, photo_filename)

    schedule = review_scheduler.schedule_new_problem(stars)

    with _lock:
        try:
            conn = _get_conn()
            if conn.execute(
                "SELECT id FROM review_problems WHERE is_deleted = 0 AND subject_id = ? AND LOWER(name) = LOWER(?)",
                (subject_id, name),
            ).fetchone():
                raise DuplicateNameError(f'A problem named "{name}" already exists in this subject.')
            cur = conn.execute(
                """
                INSERT INTO review_problems (
                    topic_id, subject_id, name, stars, description_type,
                    description_text, description_photo_path, description_link,
                    schedule_stage, next_review_date, sync_id, updated_at, device_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    topic_id, subject_id, name, stars, description_type,
                    description_text, photo_path, description_link,
                    schedule["schedule_stage"], schedule["next_review_date"].isoformat(),
                    uuid.uuid4().hex, datetime.now().isoformat(), device_id.get_device_id(),
                ),
            )
            conn.commit()
            problem_id = cur.lastrowid
        except DuplicateNameError:
            raise
        except Exception:
            logger.exception("review_store.create_problem failed for %s", name)
            return None
    sync_trigger.note_change()
    return get_problem(problem_id)


def update_problem(
    problem_id, subject_id, name, stars, description_type,
    description_text=None, description_link=None,
    photo_bytes=None, photo_filename=None,
):
    """Edits a problem's editable fields (right-click > Edit Problem in the
    Review tab). Review history/schedule (review_count, last_reviewed_at,
    fastest_time_seconds, schedule_stage, next_review_date) is untouched --
    editing details isn't a review attempt. A new photo is only saved (and
    the old file left behind, matching create_problem/save_photo_bytes'
    never-delete-old-files behavior) when photo_bytes is given; otherwise
    the existing description_photo_path is kept as-is."""
    if description_type not in ("text", "photo", "link"):
        return None

    with _lock:
        try:
            conn = _get_conn()
            row = conn.execute(
                "SELECT description_photo_path FROM review_problems WHERE id = ?", (problem_id,)
            ).fetchone()
            if row is None:
                return None
            photo_path = row["description_photo_path"]
        except Exception:
            logger.exception("review_store.update_problem failed to load %s", problem_id)
            return None

    if description_type == "photo" and photo_bytes is not None:
        photo_path = save_photo_bytes(photo_bytes, photo_filename)
    elif description_type != "photo":
        photo_path = None

    with _lock:
        try:
            conn = _get_conn()
            if conn.execute(
                "SELECT id FROM review_problems WHERE is_deleted = 0 AND subject_id = ? AND LOWER(name) = LOWER(?) AND id != ?",
                (subject_id, name, problem_id),
            ).fetchone():
                raise DuplicateNameError(f'A problem named "{name}" already exists in this subject.')
            conn.execute(
                """
                UPDATE review_problems SET
                    subject_id = ?, name = ?, stars = ?, description_type = ?,
                    description_text = ?, description_photo_path = ?, description_link = ?,
                    updated_at = ?, device_id = ?
                WHERE id = ?
                """,
                (
                    subject_id, name, stars, description_type,
                    description_text, photo_path, description_link,
                    datetime.now().isoformat(), device_id.get_device_id(),
                    problem_id,
                ),
            )
            conn.commit()
        except DuplicateNameError:
            raise
        except Exception:
            logger.exception("review_store.update_problem failed for %s", problem_id)
            return None

    sync_trigger.note_change()
    return get_problem(problem_id)


def start_review(problem_id):
    """Logs a start timestamp for a review attempt (persisted -- see
    _active_sessions above) and hands back an opaque token the caller must
    pass to finish_review(). Returns None if the problem doesn't exist, or
    if a different review is already being timed.

    get_active_review()'s docstring has always claimed "only one review is
    ever timed at once", but until now that was only enforced by
    qt_ui/review_tab.py's own private UI flag (_is_reviewing) -- this
    function itself had no guard, and api_server.py's
    POST /review/problems/<id>/start route called it directly with none
    either. Calling this while a review was already active silently created
    a second _active_sessions entry that _only_active_entry_locked()/
    get_active_review() would then just as silently ignore (dict insertion
    order picks a winner), with no pause/resume/auto-pause ever reaching the
    other one. Reusing the same None already returned for "problem doesn't
    exist" keeps this function's signature/contract unchanged -- callers
    that already handle a None token sensibly for one reason continue to,
    though a caller that wants to tell the two apart in its own messaging
    can call get_problem(problem_id) itself (None there means "doesn't
    exist"; non-None combined with a None token here means "busy"). A stale
    leftover entry for a problem that's since been deleted can't be the
    reason this returns None for a *valid* problem_id -- see delete_topic()
    below, which evicts any active-session entry for a problem it deletes,
    and _ensure_active_sessions_loaded(), which does the same once for
    whatever ACTIVE_SESSION_PATH had on disk from before that cleanup
    existed.

    The existence check is deliberately re-run a second time inside the
    same `with _lock:` section that does the insert below -- a red-team
    pass found that the first check (before _lock is ever taken) leaves a
    window where delete_topic() can run in between: it takes _lock, deletes
    the problem, evicts any *already-inserted* _active_sessions entry for
    it (there isn't one yet -- this thread hasn't inserted), and releases
    the lock, all before this function gets to insert its own entry. That
    left a permanently orphaned entry for a now-deleted problem that
    nothing ever cleans up, jamming the one-review-at-a-time guard shut for
    the rest of the process's life. The re-check can't just call
    get_problem() again -- that takes _lock itself, and _lock is a plain,
    non-reentrant threading.Lock, so calling it while already holding _lock
    would deadlock -- it re-runs the same query directly against the
    connection instead, the same way delete_topic() below already reads
    from the DB while holding _lock.

    If a pomodoro session is currently active and on its break phase, the
    new entry starts already paused (auto_paused=True) instead of running.
    session_manager._advance_pomodoro_locked() only calls
    auto_pause_for_break() at the exact moment a pomodoro's phase flips
    focus -> break (edge-triggered) -- it has no idea a *new* independent
    review is about to start partway through a break that's already in
    progress, so without this check a review started mid-break would tick
    as "worked" for the rest of that break. Checked here, before _lock is
    acquired below: session_manager has its own separate lock, and calling
    into it while holding review_store's _lock would risk lock-ordering
    trouble the other direction (_advance_pomodoro_locked calls this
    module's auto_pause_for_break()/auto_resume_from_break() while holding
    session_manager's lock, so review_store must never call back into
    session_manager while holding its own)."""
    _ensure_active_sessions_loaded()
    if get_problem(problem_id) is None:
        return None

    # Local import, not a module-level one: session_manager doesn't import
    # review_store at module scope either (see its own local imports in
    # _advance_pomodoro_locked()) -- keeping this local matches that
    # existing convention and avoids turning this into a real circular
    # import if that ever changes.
    import session_manager
    status = session_manager.get_status()
    start_paused = bool(status["isActive"] and status["isBreak"])

    token = uuid.uuid4().hex
    now = datetime.now()
    with _lock:
        if _active_sessions:
            return None
        # Re-verify the problem still exists now that _lock is actually
        # held -- see this function's own docstring above for why the
        # first check up top isn't enough on its own, and why this can't
        # just call get_problem() again (it would deadlock on _lock).
        try:
            conn = _get_conn()
            row = conn.execute(f"{_PROBLEM_SELECT} WHERE p.id = ? AND p.is_deleted = 0", (problem_id,)).fetchone()
        except Exception:
            logger.exception("review_store.start_review failed re-checking %s", problem_id)
            return None
        if row is None:
            return None
        _active_sessions[token] = {
            "problem_id": problem_id,
            "started_at": now,
            # accumulated_seconds + (now - resumed_at) is elapsed time -- the
            # same running-total-plus-current-stretch shape as session_manager's
            # own pause/resume math. resumed_at is None exactly while paused;
            # auto_paused distinguishes "paused for a pomodoro break" (see
            # auto_pause_for_break()) from a manual pause, so resuming when the
            # break ends doesn't undo a pause the user made themselves.
            "accumulated_seconds": 0,
            "resumed_at": None if start_paused else now,
            "auto_paused": start_paused,
        }
        _save_active_sessions()
    return token


def start_review_with_elapsed(problem_id, elapsed_seconds, paused=False):
    """start_review() for a review that has already been running (it handed its own session over): the
    elapsed time carries on from where it was, and it can start paused."""
    token = start_review(problem_id)
    if token is None:
        return None
    with _lock:
        entry = _active_sessions[token]
        entry["accumulated_seconds"] = int(elapsed_seconds)
        if paused:
            entry["resumed_at"] = None
        else:
            entry["resumed_at"] = datetime.now()
        entry["auto_paused"] = False
        _save_active_sessions()
    return token


def park_active_review():
    """Sets the review being timed aside, paused and out of the running slot,
    so a different review can start. Returns its token (pass it to
    unpark_review()), or None if nothing is being timed."""
    _ensure_active_sessions_loaded()
    _ensure_parked_loaded()
    with _lock:
        token, entry = _only_active_entry_locked()
        if entry is None:
            return None
        entry["accumulated_seconds"] = _elapsed_seconds_locked(entry)
        entry["resumed_at"] = None
        entry["auto_paused"] = False
        _parked_reviews[token] = _active_sessions.pop(token)
        _save_active_sessions()
        _save_parked()
        return token


def unpark_review(token):
    """Brings a set-aside review back as the running one (it resumes timing,
    or starts paused if a pomodoro is on its break, like start_review()).
    False if there is no such review or another one is already running."""
    _ensure_active_sessions_loaded()
    _ensure_parked_loaded()
    import session_manager
    status = session_manager.get_status()
    start_paused = bool(status["isActive"] and status["isBreak"])
    with _lock:
        if _active_sessions or token not in _parked_reviews:
            return False
        entry = _parked_reviews.pop(token)
        entry["resumed_at"] = None if start_paused else datetime.now()
        entry["auto_paused"] = start_paused
        _active_sessions[token] = entry
        _save_active_sessions()
        _save_parked()
        return True


def list_parked_reviews():
    """The set-aside reviews, oldest first, each with its frozen elapsed time.
    One whose problem has been deleted is left out."""
    _ensure_parked_loaded()
    with _lock:
        items = [(token, dict(entry)) for token, entry in _parked_reviews.items()]
    result = []
    for token, entry in items:
        problem = get_problem(entry["problem_id"])
        if problem is None:
            continue
        result.append({
            "token": token,
            "problemId": problem["id"],
            "problemName": problem["name"],
            "subjectName": problem["subjectName"],
            "startedAt": entry["started_at"].isoformat(),
            "elapsedSeconds": entry.get("accumulated_seconds", 0),
        })
    return result


def abandon_parked_review(token):
    """Throws a set-aside review away without logging anything."""
    _ensure_parked_loaded()
    with _lock:
        if _parked_reviews.pop(token, None) is not None:
            _save_parked()


def abandon_review(session_token):
    """Discards a started review without logging anything: no review_sessions
    row, no stat updates. The elapsed task session time still counts because
    session_manager tracks it independently."""
    _ensure_active_sessions_loaded()
    with _lock:
        if _active_sessions.pop(session_token, None) is not None:
            _save_active_sessions()


# The Add Problem dialog's "Start First Attempt" timing has no problem row (so
# no _active_sessions entry -- those are keyed to a real problem) until the
# attempt is finished and the problem saved, which used to make it entirely
# invisible to GET /status and the browser extension whenever a different
# session was already active. The Qt banner (the only thing that owns that
# timer) publishes a small in-memory snapshot here on every tick instead;
# deliberately NOT folded into get_active_review(), whose other callers
# (review_tab.py's restart-recovery and independent-review pause logic)
# assume every entry there is a real, problem-backed review.
_FIRST_ATTEMPT_STALE_SECONDS = 10
_first_attempt = None


def _first_attempt_path():
    return os.path.join(os.path.dirname(ACTIVE_SESSION_PATH), "first_attempt.json")


_first_attempt_saved = None   # (elapsed, paused, monotonic second) of the last write, to skip redundant ones


def _save_first_attempt_locked(snapshot):
    """Keeps a first attempt that no task session is driving on disk, so a restart can bring it back
    (the banner that times it, and the in-memory snapshot above, die with the process). Written when
    it pauses or resumes, and otherwise at most every few seconds."""
    global _first_attempt_saved
    key = (snapshot["elapsed_seconds"] // 5, snapshot["is_paused"])
    if _first_attempt_saved == key:
        return
    _first_attempt_saved = key
    data = {k: v for k, v in snapshot.items() if k != "published_at"}
    data["saved_at"] = datetime.now().isoformat()
    try:
        path = _first_attempt_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


def publish_first_attempt(topic_id, started_at_iso, elapsed_seconds, is_paused, auto_paused=False, event_id=None):
    """Called by the first-attempt banner every tick. Anything not
    re-published for _FIRST_ATTEMPT_STALE_SECONDS reads as gone, so a banner
    that vanished without calling clear_first_attempt() (crash, an
    unforeseen exit path) can never leave a phantom timer in /status.
    It is also saved to disk (see saved_first_attempt()) so a restart doesn't lose it."""
    global _first_attempt
    with _lock:
        _first_attempt = {
            "topic_id": topic_id,
            "event_id": event_id,
            "started_at": started_at_iso,
            "elapsed_seconds": int(elapsed_seconds),
            "is_paused": bool(is_paused),
            "auto_paused": bool(auto_paused),
            "published_at": datetime.now(),
        }
        _save_first_attempt_locked(_first_attempt)


def saved_first_attempt():
    """The first attempt that was running when the app last stopped, or None:
    {topic_id, event_id, started_at, elapsed_seconds, is_paused}. Time the app was closed is not counted."""
    try:
        with open(_first_attempt_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("topic_id"):
        return None
    return data


def clear_first_attempt():
    global _first_attempt, _first_attempt_request, _first_attempt_saved
    with _lock:
        _first_attempt = None
        _first_attempt_request = None
        _first_attempt_saved = None
        try:
            os.remove(_first_attempt_path())
        except OSError:
            pass


# A first attempt has no review_store row, so the extension cannot pause it the way it
# pauses a real review: it leaves a request here instead, and the banner that owns the
# timer (qt_ui/review_tab.py) applies it on its next tick. The published snapshot is
# updated at once so /status already shows the new state.
_first_attempt_request = None


def request_first_attempt(action):
    """action is "pause" or "resume". Returns True if a first attempt is running to act on."""
    global _first_attempt_request
    if action not in ("pause", "resume"):
        return False
    current = get_first_attempt()
    if current is None:
        return False
    with _lock:
        _first_attempt_request = action
        if _first_attempt is not None:
            _first_attempt["elapsed_seconds"] = int(current["elapsedSeconds"])
            _first_attempt["is_paused"] = action == "pause"
            _first_attempt["auto_paused"] = False
            _first_attempt["published_at"] = datetime.now()
    return True


def take_first_attempt_request():
    global _first_attempt_request
    with _lock:
        request, _first_attempt_request = _first_attempt_request, None
    return request


def get_first_attempt():
    """Snapshot of the first-attempt timing in progress (same keys
    get_active_review() returns, plus topicId/isFirstAttempt), or None."""
    with _lock:
        snap = dict(_first_attempt) if _first_attempt else None
    if snap is None:
        return None
    age = (datetime.now() - snap["published_at"]).total_seconds()
    if age > _FIRST_ATTEMPT_STALE_SECONDS:
        return None
    elapsed = snap["elapsed_seconds"] + (0 if snap["is_paused"] else int(age))
    return {
        "token": None,
        "problemId": None,
        "problemName": "First attempt",
        "subjectName": None,
        "subjectColor": None,
        "startedAt": snap["started_at"],
        "elapsedSeconds": elapsed,
        "isPaused": snap["is_paused"],
        "autoPaused": snap["auto_paused"],
        "isFirstAttempt": True,
        "topicId": snap["topic_id"],
    }


def get_active_review():
    """Info about the review problem currently being timed by the desktop
    UI's review banner, or None if no review is in progress -- independent
    of session_manager's own active session. A review started while a
    completely different session (e.g. a pomodoro) is already active never
    touches session_manager at all (see _begin_review's `not
    session_manager.is_active()` guard in qt_ui/review_tab.py), so it used
    to be entirely invisible to GET /status and, in turn, the browser
    extension -- ending that unrelated session made the extension show
    nothing at all, even though the review was still legitimately running
    in the desktop app. Exposing it here independent of session_manager
    lets callers (api_server.py's /status) surface it regardless.

    Only one review is ever timed at once (the UI only ever shows one
    banner), so this returns that single entry rather than a list.
    _active_sessions is mutated from the Qt main thread and can also be
    hit concurrently from an API request thread (api_server.py runs
    threaded), so both the dict lookup and the entry snapshot are taken
    under _lock -- copying only the outer dict isn't enough, since
    pause/resume mutate an entry's fields in place and a reader could
    otherwise see a torn mix of old/new fields (e.g. accumulated_seconds
    already bumped but resumed_at not yet cleared)."""
    _ensure_active_sessions_loaded()
    with _lock:
        if not _active_sessions:
            return None
        token, entry = next(iter(_active_sessions.items()))
        entry = dict(entry)
    problem = get_problem(entry["problem_id"])
    if problem is None:
        return None
    return {
        "token": token,
        "problemId": problem["id"],
        "problemName": problem["name"],
        "subjectName": problem["subjectName"],
        "subjectColor": problem["subjectColor"],
        "startedAt": entry["started_at"].isoformat(),
        "elapsedSeconds": _elapsed_seconds_locked(entry),
        "isPaused": entry.get("resumed_at") is None,
        "autoPaused": entry.get("auto_paused", False),
    }


def _elapsed_seconds_locked(entry):
    accumulated = entry.get("accumulated_seconds", 0)
    resumed_at = entry.get("resumed_at")
    if resumed_at is None:
        return accumulated
    return accumulated + int((datetime.now() - resumed_at).total_seconds())


def _only_active_entry_locked():
    """(token, entry) for the single review currently being timed, or
    (None, None) if none is. `entry` is the live dict, not a copy -- callers
    (the pause/resume functions below) must already hold _lock and must
    finish reading/mutating/saving it before releasing that lock, so the
    check, the mutation, and _save_active_sessions() all happen as one
    atomic step instead of racing another thread's start/pause/resume."""
    if not _active_sessions:
        return None, None
    return next(iter(_active_sessions.items()))


def pause_active_review():
    """Manually pauses the review currently being timed. No-op (returns
    False) if none is active or it's already paused."""
    with _lock:
        token, entry = _only_active_entry_locked()
        if entry is None or entry.get("resumed_at") is None:
            return False
        entry["accumulated_seconds"] = _elapsed_seconds_locked(entry)
        entry["resumed_at"] = None
        entry["auto_paused"] = False
        _save_active_sessions()
        return True


def resume_active_review():
    """Manually resumes the review currently being timed, whether it was
    auto-paused for a pomodoro break or paused for any other reason. No-op
    (returns False) if none is active or it's already running."""
    with _lock:
        token, entry = _only_active_entry_locked()
        if entry is None or entry.get("resumed_at") is not None:
            return False
        entry["resumed_at"] = datetime.now()
        entry["auto_paused"] = False
        _save_active_sessions()
        return True


def auto_pause_for_break():
    """Auto-pauses the review currently being timed when a pomodoro flips
    into its break phase (see session_manager._advance_pomodoro_locked) --
    break time isn't working time for the pomodoro's own session, and the
    same default applies to an independent review running alongside it.
    No-op if none is active or it's already paused for any reason (a
    manual pause a moment earlier must not get silently relabeled as
    break-caused, since that would make auto_resume_from_break() below
    wrongly resume it once the break ends)."""
    with _lock:
        token, entry = _only_active_entry_locked()
        if entry is None or entry.get("resumed_at") is None:
            return
        entry["accumulated_seconds"] = _elapsed_seconds_locked(entry)
        entry["resumed_at"] = None
        entry["auto_paused"] = True
        _save_active_sessions()


# --- sharing the running review with another computer (see sync_live.py) ---

def review_stamp():
    _ensure_active_sessions_loaded()
    with _lock:
        return _review_stamp


def export_active_review():
    """{"stamp", "endedToken", "review"} for the other computer; review is None
    when nothing is running. times are this computer's local ones."""
    _ensure_active_sessions_loaded()
    with _lock:
        review = None
        if _active_sessions:
            token, entry = next(iter(_active_sessions.items()))
            review = {
                "token": token,
                "problemId": entry["problem_id"],
                "startedAt": entry["started_at"].isoformat(),
                "accumulatedSeconds": entry.get("accumulated_seconds", 0),
                "resumedAt": entry["resumed_at"].isoformat() if entry.get("resumed_at") else None,
                "autoPaused": bool(entry.get("auto_paused", False)),
            }
        return {"stamp": _review_stamp, "endedToken": _ended_token, "review": review}


def apply_remote_review(review, ended_token, stamp):
    """Takes the running review another computer shared, if it is newer than
    ours. Returns "applied", "ignored" or "kept-local". `review` is None, or a
    dict shaped like export_active_review()'s with times in local time and
    problemId already this computer's own id for that problem.

    A newer shared "nothing running" ends our review only if it names it as the
    one that ended; otherwise ours was started while apart and is kept (and
    re-stamped so it becomes the shared one). A different running review from
    the other computer replaces ours -- only one is ever timed at once."""
    global _review_stamp, _ended_token
    if server_clock.parse(stamp) is None:
        return "ignored"
    _ensure_active_sessions_loaded()
    entry = None
    if review is not None:
        try:
            entry = {
                "problem_id": int(review["problemId"]),
                "started_at": datetime.fromisoformat(review["startedAt"]),
                "accumulated_seconds": max(0, int(review.get("accumulatedSeconds") or 0)),
                "resumed_at": datetime.fromisoformat(review["resumedAt"]) if review.get("resumedAt") else None,
                "auto_paused": bool(review.get("autoPaused")),
            }
            token = str(review["token"])
        except (KeyError, TypeError, ValueError):
            return "ignored"
    with _lock:
        if not server_clock.is_newer(stamp, _review_stamp):
            return "ignored"
        local_token = next(iter(_active_sessions), None)
        if local_token is not None and entry is None and ended_token != local_token:
            _save_active_sessions(at_least=stamp)
            return "kept-local"
        _active_sessions.clear()
        if entry is not None:
            _active_sessions[token] = entry
        _review_stamp = stamp
        _ended_token = ended_token
        _save_active_sessions(stamp=False)
    return "applied"


def auto_resume_from_break():
    """Resumes a review this module itself auto-paused for a pomodoro break,
    once that break ends -- see auto_pause_for_break(). Only acts on a
    review still marked auto_paused; a review the user already manually
    resumed during the break (resume_active_review() clears that flag) or
    one paused for an unrelated manual reason is left alone."""
    with _lock:
        token, entry = _only_active_entry_locked()
        if entry is None or not entry.get("auto_paused"):
            return
        entry["resumed_at"] = datetime.now()
        entry["auto_paused"] = False
        _save_active_sessions()


def _apply_review_outcome(problem_id, duration_seconds, self_solved, shakiness, started_at=None):
    """Shared by finish_review() and record_first_attempt(): logs the
    session, bumps review_count/last_reviewed_at, updates fastest_time,
    reschedules, and (once, from review_count == 0) records first_attempt_*
    stats. `started_at` defaults to finished_at - duration_seconds when the
    caller (record_first_attempt) never had a start_review() token to carry
    a real one."""
    finished_at = datetime.now()
    if started_at is None:
        started_at = finished_at - timedelta(seconds=duration_seconds)

    with _lock:
        try:
            conn = _get_conn()
            row = conn.execute(
                "SELECT name, stars, schedule_stage, fastest_time_seconds, fastest_time_is_solved, review_count, "
                "next_review_date, original_due_date FROM review_problems WHERE id = ?",
                (problem_id,),
            ).fetchone()
            if row is None:
                return None

            conn.execute(
                """
                INSERT INTO review_sessions
                    (problem_id, started_at, finished_at, duration_seconds, self_solved, shakiness,
                     sync_id, updated_at, device_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    problem_id, started_at.isoformat(), finished_at.isoformat(), duration_seconds,
                    int(self_solved), shakiness if self_solved else None,
                    uuid.uuid4().hex, finished_at.isoformat(), device_id.get_device_id(),
                ),
            )

            # fastest_time_seconds tracks the fastest genuine solve once one
            # exists. Until then, it stands in with the fastest "checked the
            # answer" time instead of sitting blank -- a real solve always
            # takes over from an estimate, but further checked-answer
            # attempts never overwrite a genuine solve.
            fastest = row["fastest_time_seconds"]
            fastest_is_solved = row["fastest_time_is_solved"]
            if self_solved:
                if fastest is None or not fastest_is_solved or duration_seconds < fastest:
                    fastest = duration_seconds
                    fastest_is_solved = 1
            elif not fastest_is_solved:
                if fastest is None or duration_seconds < fastest:
                    fastest = duration_seconds
                    fastest_is_solved = 0

            if self_solved:
                schedule = review_scheduler.schedule_after_review(
                    row["schedule_stage"], row["stars"], shakiness=shakiness
                )
            else:
                schedule = review_scheduler.schedule_checked_answer(
                    row["schedule_stage"], row["stars"]
                )

            # is_first_attempt is captured once, from review_count == 0 --
            # subsequent UPDATEs never touch these columns again, so they
            # stay a permanent record of how the very first attempt went
            # even after later attempts change fastest_time_seconds/stage.
            # Shakiness only means anything for a solved attempt -- "checked
            # the answer" never collects it, so it must never be persisted
            # (or later displayed) as if it had been.
            is_first_attempt = row["review_count"] == 0
            score_due = score_name = None
            first_attempt_seconds = duration_seconds if is_first_attempt else None
            first_attempt_shakiness = shakiness if (is_first_attempt and self_solved) else None
            first_attempt_self_solved = int(self_solved) if is_first_attempt else None

            conn.execute(
                """
                UPDATE review_problems SET
                    review_count = review_count + 1,
                    last_reviewed_at = ?,
                    fastest_time_seconds = ?,
                    fastest_time_is_solved = ?,
                    schedule_stage = ?,
                    next_review_date = ?,
                    original_due_date = NULL,
                    first_attempt_seconds = COALESCE(first_attempt_seconds, ?),
                    first_attempt_shakiness = COALESCE(first_attempt_shakiness, ?),
                    first_attempt_self_solved = COALESCE(first_attempt_self_solved, ?),
                    updated_at = ?,
                    device_id = ?
                WHERE id = ?
                """,
                (
                    finished_at.isoformat(), fastest, fastest_is_solved,
                    schedule["schedule_stage"], schedule["next_review_date"].isoformat(),
                    first_attempt_seconds, first_attempt_shakiness, first_attempt_self_solved,
                    finished_at.isoformat(), device_id.get_device_id(),
                    problem_id,
                ),
            )
            conn.commit()
            if not is_first_attempt:
                score_due, score_name = row["original_due_date"] or row["next_review_date"], row["name"]
        except Exception:
            logger.exception("review_store._apply_review_outcome failed for problem %s", problem_id)
            try:
                conn.rollback()
            except Exception:
                pass
            return None

    if score_due:
        try:
            import score_store
            score_store.record_review(f"{problem_id}:{finished_at.isoformat()}", score_due, finished_at.date(), score_name)
        except Exception:
            logger.exception("score_store.record_review failed")

    sync_trigger.note_change()
    return get_problem(problem_id)


def peek_active_review_problem_id(session_token):
    """The problem_id a still-active session_token belongs to, without
    consuming it (finish_review() below is the only thing that actually
    pops it) -- or None if the token is unknown/already used.

    Exists so a caller that needs to verify a token belongs to a specific
    problem (api_server.py's POST /review/problems/<id>/finish route) can
    do that check BEFORE calling finish_review(), instead of after. A
    red-team pass found the route used to call finish_review(session_token)
    first -- which commits its side effects (logs the review, bumps
    review_count, reschedules the problem) immediately -- and only checked
    whether the returned problem's id matched the URL's problem_id
    afterward. A token sent to the wrong problem's finish URL got silently
    recorded against the CORRECT problem while the client was told 409
    "doesn't belong to this problem", with the token now permanently
    burned and no way to retry."""
    _ensure_active_sessions_loaded()
    with _lock:
        entry = _active_sessions.get(session_token)
        return entry["problem_id"] if entry is not None else None


def finish_review(session_token, self_solved=True, shakiness=3, duration_seconds=None):
    """Ends a review started via start_review(): logs the session, bumps
    review_count/last_reviewed_at, and reschedules the problem.

    self_solved=True  → advance schedule stage; update fastest_time if new best.
    self_solved=False → keep stage; schedule tomorrow; fastest_time unchanged.
    shakiness (1–5)   → 1 solid, 5 very shaky; higher shakiness shortens the
                        next interval (only applies when self_solved=True).

    duration_seconds, if given, is used as-is instead of being recomputed
    from raw wall-clock time here -- callers with a paused/resumed review
    (qt_ui/review_tab.py's _ReviewBanner) already track pause-aware elapsed
    time themselves, and recomputing "now - started_at" from scratch would
    silently count paused time (and any time the PC was off) as worked.

    Returns the updated problem dict, or None if the token is unknown/already used."""
    _ensure_active_sessions_loaded()
    with _lock:
        entry = _active_sessions.pop(session_token, None)
        if entry is None:
            return None
        _save_active_sessions()

    started_at = entry["started_at"]
    if duration_seconds is None:
        # Pause-aware elapsed time the store has tracked itself (see
        # pause_active_review()/resume_active_review()), not raw wall-clock
        # time since start, which would count paused minutes as solving time.
        duration_seconds = max(0, _elapsed_seconds_locked(entry))
    outcome = _apply_review_outcome(
        entry["problem_id"], duration_seconds, self_solved, shakiness, started_at=started_at
    )
    if outcome is None and get_problem(entry["problem_id"]) is not None:
        # The write failed but the problem still exists: put the review back
        # so the caller can retry instead of losing it with a misleading
        # "invalid or already-used" answer. (A deleted problem stays gone.)
        with _lock:
            _active_sessions[session_token] = entry
            _save_active_sessions()
    return outcome


def finish_review_for_problem(problem_id, duration_seconds, self_solved=True, shakiness=3, started_at=None):
    """Same outcome as finish_review(), but keyed directly on problem_id
    instead of a start_review() token -- for a review resumed after an app
    restart (see qt_ui/review_tab.py's _TopicView._resume_if_active), where
    the original token lived only in _active_sessions (deliberately
    in-memory, see its docstring) and didn't survive. session_manager's own
    persisted state is what supplies problem_id/started_at/duration_seconds
    in that case."""
    return _apply_review_outcome(problem_id, max(0, int(duration_seconds)), self_solved, shakiness, started_at=started_at)


NEW_REVIEW_MINUTES = 50


def estimate_minutes(sessions):
    """How long to plan for one review, from its history (newest first, as list_sessions gives it): 50 for a
    problem never reviewed or lately not solved alone; otherwise its slowest recent solve plus some slack."""
    recent = sessions[:3]
    if not recent or any(s.get("selfSolved") is False for s in recent):
        return NEW_REVIEW_MINUTES
    slowest = max(s["durationSeconds"] for s in recent) / 60
    return min(90, max(15, math.ceil(slowest * 1.3 / 5) * 5))


def list_sessions(problem_id):
    """Full log of every review ever finished for a problem -- start/finish
    time, duration, and outcome (self_solved/shakiness), newest first. This
    is the raw history behind the aggregate stats (fastest time, review
    count, first-attempt snapshot) shown elsewhere."""
    with _lock:
        try:
            conn = _get_conn()
            rows = conn.execute(
                "SELECT * FROM review_sessions WHERE problem_id = ? AND is_deleted = 0 ORDER BY finished_at DESC",
                (problem_id,),
            ).fetchall()
            return [
                {
                    "id": row["id"],
                    "startedAt": row["started_at"],
                    "finishedAt": row["finished_at"],
                    "durationSeconds": row["duration_seconds"],
                    "selfSolved": bool(row["self_solved"]) if row["self_solved"] is not None else None,
                    "shakiness": row["shakiness"],
                }
                for row in rows
            ]
        except Exception:
            logger.exception("review_store.list_sessions failed for problem %s", problem_id)
            return []


def all_session_history():
    """{problem id: [(seconds, shakiness), ...]} newest first, for estimating how long a review will take."""
    with _lock:
        try:
            rows = _get_conn().execute(
                "SELECT problem_id, duration_seconds, shakiness FROM review_sessions "
                "WHERE duration_seconds > 0 AND is_deleted = 0 ORDER BY finished_at DESC").fetchall()
        except Exception:
            logger.exception("review_store.all_session_history failed")
            return {}
    history = {}
    for row in rows:
        history.setdefault(row["problem_id"], []).append((row["duration_seconds"], row["shakiness"]))
    return history


def find_problem(subject_id, name):
    """The live problem called `name` in this subject (any capitalisation), or None."""
    with _lock:
        try:
            row = _get_conn().execute(
                "SELECT id FROM review_problems WHERE is_deleted = 0 AND subject_id = ? AND LOWER(name) = LOWER(?)",
                (subject_id, (name or "").strip()),
            ).fetchone()
        except Exception:
            logger.exception("review_store.find_problem failed")
            return None
    return get_problem(row["id"]) if row else None


def record_first_attempt(problem_id, duration_seconds, self_solved=True, shakiness=3):
    """Records a review that was timed *before* the problem's form was ever
    filled in -- the Add Problem dialog's "Start First Attempt" button opens
    a bare timer with no problem_id to attach a start_review() token to, so
    this takes the elapsed seconds directly once the problem has actually
    been saved. Same scoring/scheduling as finish_review()."""
    return _apply_review_outcome(problem_id, max(0, int(duration_seconds)), self_solved, shakiness)
