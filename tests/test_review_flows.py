"""Every short sequence of start, first attempt, pause, resume, finish and both End buttons: no button does nothing,
and no unfinished review goes missing."""
import itertools
import os

import pytest

pytest.importorskip("PySide6")

import review_store
import session_manager
import tasks_store
from qt_ui import review_tab

ACTIONS = ("start1", "start2", "first", "pause", "resume", "finish", "end", "endrow")
LENGTH = int(os.environ.get("CARMEN_FLOW_LENGTH", "3"))


def _open_reviews(tab):
    """A sorted list of the unfinished reviews on the page: problem ids, 0 for a first attempt."""
    found = [row["problemId"] or 0 for row in tab._parked_rows()]
    if tab.banner.is_running():
        found.append(tab.banner.current_problem_id() or 0)
    return sorted(found)


def _run(qtbot, linked, steps):
    topic = review_store.create_topic("T")
    subject = review_store.create_subject(topic["id"], "S", "#4A90D9")
    if linked:
        task = tasks_store.create_task({"name": "Math", "lockMode": "soft", "dailyMinutes": 60})
        review_store.update_topic_link(topic["id"], task["id"])
    problems = [review_store.create_problem(topic["id"], subject["id"], n, stars=3, description_type="text",
                                            description_text="x") for n in ("a", "b")]
    tab = review_tab.ReviewTab()
    qtbot.addWidget(tab)
    tab.confirm_switch = lambda *a: True
    review_tab._confirm = lambda *a: True       # restored by the test's monkeypatch
    view = tab._topic_views[topic["id"]]
    done = []
    for step in steps:
        before = _open_reviews(tab)
        done.append(step)
        if step.startswith("start"):
            pid = problems[int(step[-1]) - 1]["id"]
            view._start_problem(review_store.get_problem(pid))
            window = review_tab._open_popups.get(("start", pid))
            if window is not None and window.isVisible():
                window._do_start()
            assert tab.banner.current_problem_id() == pid, done
            assert _open_reviews(tab) == sorted(before + ([] if pid in before else [pid])), done
        elif step == "first":
            dialog = review_tab._AddProblemDialog(topic["id"], on_added=lambda _p: None,
                                                  on_start_first_attempt=view._start_first_attempt)
            qtbot.addWidget(dialog)
            dialog.show()
            already = linked and 0 in before
            dialog._start_first_attempt()
            if already:
                assert dialog.isVisible() and "already open" in dialog._first_attempt_status.text(), done
                assert _open_reviews(tab) == before, done
                dialog.close()
                continue
            assert tab.banner.is_running() and tab.banner.current_problem_id() is None, done
            assert _open_reviews(tab) == sorted(before + [0]), done
        elif step == "pause" and tab.banner.is_running():
            tab.banner._pause_resume()
            assert _open_reviews(tab) == before, done
        elif step == "resume" and tab._parked_rows():
            wanted = tab._parked_rows()[0]["problemId"]
            tab._resume_row(tab._parked_rows()[0])
            assert tab.banner.is_running() and tab.banner.current_problem_id() == wanted, done
            assert _open_reviews(tab) == before, done
        elif step == "finish" and tab.banner.is_running():
            shown = tab.banner.current_problem_id() or 0
            tab.banner._finish()
            window = review_tab._open_popups[("finish", tab.banner)]
            window._set_method(True)
            window._submit()
            left = list(before)
            left.remove(shown)
            assert _open_reviews(tab) == left, done
        elif step == "end" and tab.banner.is_running():
            left = list(before)
            left.remove(tab.banner.current_problem_id() or 0)
            tab.banner._end_early()
            assert _open_reviews(tab) == left, done
        elif step == "endrow" and tab._parked_rows():
            row = tab._parked_rows()[0]
            left = list(before)
            left.remove(row["problemId"] or 0)
            tab._end_row(row)
            assert _open_reviews(tab) == left, done


def _reset():
    while session_manager.get_status()["isActive"]:
        session_manager.end_session("manual")
    for popup in list(review_tab._popup_refs):
        popup.hide()
    review_tab._open_popups.clear()


@pytest.mark.parametrize("linked", [False, True])
def test_review_flows(qtbot, linked, tmp_path, monkeypatch, isolate_review_db, isolate_state, isolate_config):
    monkeypatch.setattr(review_tab, "_confirm", lambda *a: True)
    failures = {}
    for number, steps in enumerate(itertools.product(ACTIONS, repeat=LENGTH)):
        for path in (review_store.ACTIVE_SESSION_PATH, review_store._parked_path(), review_store._first_attempt_path()):
            if os.path.exists(path):
                os.remove(path)
        review_store._active_sessions.clear()
        review_store._parked_reviews.clear()
        conn = review_store._get_conn()
        for table in ("review_sessions", "review_problems", "review_subjects", "review_topics"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
        _reset()
        try:
            _run(qtbot, linked, steps)
        except Exception as exc:
            failures.setdefault(f"{type(exc).__name__}: {" | ".join(str(exc).splitlines()[:4])[:220]}", steps)
    _reset()
    assert not failures, "\n".join(f"{v} -> {k}" for k, v in list(failures.items())[:12])
