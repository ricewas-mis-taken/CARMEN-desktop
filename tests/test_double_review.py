"""One problem, one review: however many windows were left open or minimised."""
import review_store
import session_manager
import tasks_store
import qt_ui.review_tab as review_tab


def _setup(qtbot, linked=True):
    topic = review_store.create_topic("Math")
    subject = review_store.create_subject(topic["id"], "Algebra", "#4A90D9")
    if linked:
        task = tasks_store.create_task({"name": "Study", "targetMinutes": 60})
        review_store.update_topic_link(topic["id"], task["id"])
    problem = review_store.create_problem(
        topic["id"], subject["id"], "Solve it", stars=3, description_type="text", description_text="x")
    tab = review_tab.ReviewTab()
    qtbot.addWidget(tab)
    return tab, tab._topic_views[topic["id"]], problem


def _windows(kind):
    from PySide6.QtWidgets import QApplication
    return [w for w in QApplication.topLevelWidgets() if isinstance(w, kind) and w.isVisible()]


def test_opening_a_problem_again_brings_back_the_minimised_window(
        qtbot, isolate_review_db, isolate_state):
    _tab, view, problem = _setup(qtbot)
    view._start_problem(problem)
    first = _windows(review_tab._ReviewStartDialog)
    assert len(first) == 1
    first[0].showMinimized()
    view._start_problem(problem)
    now = _windows(review_tab._ReviewStartDialog)
    assert len(now) == 1 and not now[0].isMinimized()          # still just the one
    now[0].close()


def test_a_stale_start_window_cannot_start_the_review_twice(
        qtbot, isolate_review_db, isolate_state):
    tab, view, problem = _setup(qtbot)
    old = review_tab._ReviewStartDialog(problem, on_start=view._start_from_window)
    new = review_tab._ReviewStartDialog(problem, on_start=view._start_from_window)
    new._do_start()
    token_before = tab.banner._session_token
    old._do_start()
    assert tab.banner._session_token == token_before
    assert review_store.get_active_review() is None          # only the task session times it
    assert tab.banner.current_problem_id() == problem["id"]
    tab.banner._end_early()


def test_finish_pressed_twice_records_the_review_once(
        qtbot, isolate_review_db, isolate_state):
    tab, view, problem = _setup(qtbot)
    view._begin_review(problem)
    tab.banner._finish()
    review_tab.finish_review_for_status(session_manager.get_status())
    tab.banner._finish()
    dialogs = _windows(review_tab._PostReviewDialog)
    assert len(dialogs) == 1
    dialogs[0]._solved_btn.setChecked(True)
    dialogs[0]._submit()
    assert len(review_store.list_sessions(problem["id"])) == 1


def test_card_finish_twice_records_the_review_once(
        qtbot, isolate_review_db, isolate_state):
    _tab, _view, problem = _setup(qtbot, linked=False)
    token = review_store.start_review(problem["id"])
    review_tab.finish_review_from_card(token, "Solve it", 60)
    review_tab.finish_review_from_card(token, "Solve it", 60)
    dialogs = _windows(review_tab._PostReviewDialog)
    assert len(dialogs) == 1
    dialogs[0]._solved_btn.setChecked(True)
    dialogs[0]._submit()
    assert len(review_store.list_sessions(problem["id"])) == 1
