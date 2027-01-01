"""A "USACO review: X" block is the review of X: one clock, on the Review page too."""
from datetime import datetime, timedelta

import pytest

import block_end
import review_store
import session_history
import session_manager as sm
import tasks_store
from qt_ui import finish_card, pause_reason, review_tab


@pytest.fixture
def page(qtbot, isolate_state, isolate_review_db, isolate_config, tmp_path, monkeypatch):
    monkeypatch.setattr(tasks_store, "TASKS_PATH", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(finish_card.plan_inbox, "plan_folder", lambda: str(tmp_path))
    task = tasks_store.create_task({"name": "usaco", "targetMinutes": 30})
    topic = review_store.create_topic("USACO")
    review_store.update_topic_link(topic["id"], task["id"])
    subject = review_store.create_subject(topic["id"], "Rectangles", "#4A90D9")
    problems = {n: review_store.create_problem(topic["id"], subject["id"], n, 3, "text", description_text="x")
                for n in ("Blocked Billboard", "Blocked Billboard II", "Milk Measurement")}
    tab = review_tab.ReviewTab()
    qtbot.addWidget(tab)
    tab.problems = problems
    return tab


def begin(title="USACO review: Blocked Billboard II"):
    sm.start_session(50, "hard", [], [], source="plan", event_id="t", event_title=title)
    return block_end.start_review(sm)


def test_the_block_starts_its_own_review_and_not_the_one_with_a_similar_name(page):
    assert begin()
    page._follow_active_review()
    assert page.banner.current_problem_id() == page.problems["Blocked Billboard II"]["id"]
    assert not block_end.start_review(sm)                        # once


def test_other_blocks_start_no_review(page):
    assert not begin("USACO full mock") and not begin("USACO review: Something Unknown") and not begin("Physics: springs")
    assert sm.get_status()["reviewProblemId"] is None


def test_an_old_paused_review_makes_room_and_waits(page):
    """Dec 31: a review paused two days earlier sat on the page, so the block's own never showed."""
    old = page.problems["Milk Measurement"]["id"]
    review_store.start_review(old)
    review_store.pause_active_review()
    page._follow_active_review()
    assert page.banner.current_problem_id() == old
    begin()
    page._follow_active_review()
    assert page.banner.current_problem_id() == page.problems["Blocked Billboard II"]["id"]
    assert [r["problemId"] for r in page._parked_rows()] == [old]
    page._follow_active_review()
    assert page.banner.current_problem_id() != old


def test_it_comes_back_after_a_restart(page, qtbot):
    begin()
    again = review_tab.ReviewTab()
    qtbot.addWidget(again)
    again._follow_active_review()
    assert again.banner.current_problem_id() == page.problems["Blocked Billboard II"]["id"]


def test_pausing_either_one_pauses_both_and_asks_why(page, monkeypatch):
    begin()
    page._follow_active_review()
    asked = []
    monkeypatch.setattr(pause_reason, "ask", lambda anchor, *a: asked.append(1))
    page.banner._pause_resume()
    assert asked and not sm.get_status()["isPaused"]             # not before he says why
    sm.pause_session("break")
    assert page.banner._currently_paused()
    page.banner._pause_resume()
    assert not sm.get_status()["isPaused"]


def test_finish_on_the_review_page_logs_it_once_ends_the_block_and_offers_the_time(page, monkeypatch):
    offered = []
    monkeypatch.setattr(finish_card, "after_review", offered.append)
    begin()
    page._follow_active_review()
    problem = page.problems["Blocked Billboard II"]["id"]
    page.banner._finish()
    review_tab._open_popups[("finish", page.banner)]._on_submit(True, 2)
    assert len(review_store.list_sessions(problem)) == 1 and not sm.get_status()["isActive"]
    assert offered == ["USACO review: Blocked Billboard II"]
    assert session_history.load_all()[-1]["reason"].startswith("done early")


def test_end_on_the_review_page_asks_like_the_block_does(page, monkeypatch):
    asked = []
    monkeypatch.setattr(finish_card, "end_running", lambda: asked.append(1) or True)
    begin()
    page._follow_active_review()
    page.banner._end_early()
    assert asked and page.banner.is_running() and sm.get_status()["isActive"]


def test_time_from_a_block_that_was_cut_in_two_adds_up(page):
    now = datetime.now().replace(hour=12)
    title = "USACO review: Blocked Billboard II"
    for start, minutes in ((now - timedelta(minutes=60), 20), (now - timedelta(minutes=30), 10)):
        session_history.append_entry({"source": "plan", "eventTitle": title, "startTime": start.isoformat(),
                                      "endTime": (start + timedelta(minutes=minutes)).isoformat(), "violationLog": []})
    assert block_end.seconds_before(title, now.isoformat()) == 1800
    assert block_end.seconds_before("Other", now.isoformat()) == 0


@pytest.mark.parametrize("source", ["task", "manual"])
def test_a_block_the_bot_or_he_started_is_timed_on_the_review_page_too(page, source):
    """Jan 1: the bot started "USACO review: Blocked Billboard" itself, and the Review page never began."""
    sm.start_session(50, "hard", [], [], source=source, event_id="t", event_title="USACO review: Blocked Billboard")
    assert block_end.start_review(sm)
    page._follow_active_review()
    assert page.banner.current_problem_id() == page.problems["Blocked Billboard"]["id"]
    assert page.banner.is_running()
