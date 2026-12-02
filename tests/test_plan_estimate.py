"""plan_estimate: plan-line minutes from real data (reviews due, a task's goal, counted work)."""
from datetime import date

import pytest

import plan_estimate
import plan_ml
import review_store
import tasks_store

TODAY = date.today()


@pytest.fixture(autouse=True)
def isolated(isolate_review_db, isolate_state, tmp_path, monkeypatch):
    monkeypatch.setattr(plan_ml, "EXAMPLES_PATH", str(tmp_path / "ex.json"))
    monkeypatch.setattr(plan_ml, "REPORTS_PATH", str(tmp_path / "rep.jsonl"))
    monkeypatch.setattr(plan_ml, "_model", None)


def _due_problems(topic_name, n, minutes_each=None):
    topic = review_store.create_topic(topic_name)
    subject = review_store.list_subjects(topic["id"])[0] if review_store.list_subjects(topic["id"]) else \
        review_store.create_subject(topic["id"], "General", {"Chemistry": "#5B8DEF", "History": "#e53935", "Physics": "#43a047"}[topic_name])
    made = []
    for i in range(n):
        problem = review_store.create_problem(topic["id"], subject["id"], f"{topic_name} {i}", stars=3,
                                              description_type="text", description_text="x")
        made.append(problem)
        conn = review_store._get_conn()
        conn.execute("UPDATE review_problems SET next_review_date = ? WHERE id = ?", (TODAY.isoformat(), problem["id"]))
        conn.commit()
    due = review_store.problems_between(TODAY, TODAY)
    assert len([p for p in due if p["topicId"] == topic["id"]]) == n, "new problems should be due today"
    if minutes_each:
        history = {p["id"]: [(minutes_each * 60, 3)] for p in made}
        return topic, made, history
    return topic, made, None


def test_finish_all_reviews_adds_up_what_is_actually_due(monkeypatch):
    topic, made, history = _due_problems("Chemistry", 4, minutes_each=12)
    monkeypatch.setattr(review_store, "all_session_history", lambda: history)
    found = plan_estimate.estimate("finish all review", TODAY)
    assert found["kind"] == "review"
    assert 45 <= found["minutes"] <= 60            # 4 x (12 min + 1 min switching), not a flat 30
    assert "4 reviews due" in found["why"]


def test_a_named_topic_counts_only_its_reviews(monkeypatch):
    _due_problems("Chemistry", 3)
    _due_problems("History", 2)
    found = plan_estimate.estimate("do my history reviews", TODAY)
    assert "2 reviews due in History" in found["why"]


def test_nothing_due_says_so_instead_of_inventing_time():
    found = plan_estimate.estimate("finish all reviews", TODAY)
    assert found["minutes"] == plan_estimate.MIN_MINUTES and "Nothing is due" in found["why"]


def test_a_line_naming_a_task_uses_that_tasks_goal():
    task = tasks_store.create_task({"name": "Math", "lockMode": "soft", "dailyMinutes": 90})
    found = plan_estimate.estimate("math homework", TODAY)
    assert found is not None and found["taskId"] == task["id"]


def test_counted_work_multiplies_by_the_count():
    found = plan_estimate.estimate("read 20 pages", TODAY)
    assert found["minutes"] == 60 and "20 pages" in found["why"]


def test_plan_ml_prefers_real_data_over_a_flat_guess(monkeypatch):
    _topic, _made, history = _due_problems("Physics", 3, minutes_each=20)
    monkeypatch.setattr(review_store, "all_session_history", lambda: history)
    guess = plan_ml.predict("finish all review", TODAY)
    assert guess["label"] == "task" and guess["minutes"] >= 55 and "reviews due" in guess["minutesSource"]
    assert guess["estimateKind"] == "review"


def test_typed_minutes_still_win():
    guess = plan_ml.predict("read 20 pages 45 min", TODAY)
    assert guess["label"] == "task" and guess["minutes"] == 45 and guess["minutesSource"] == "You wrote it"


def test_a_line_naming_one_of_your_tasks_is_a_task_with_its_rules():
    task = tasks_store.create_task({"name": "Math", "lockMode": "hard", "dailyMinutes": 90})
    guess = plan_ml.predict("math homework", TODAY)
    assert guess["label"] == "task" and guess["taskId"] == task["id"]



def test_a_plan_saved_with_old_flat_guesses_is_re_estimated(monkeypatch):
    import plan_store
    monkeypatch.setattr(plan_store, "PATH", str(__import__("pathlib").Path(plan_ml.EXAMPLES_PATH).parent / "plans.json"))
    _topic, _made, history = _due_problems("Chemistry", 3, minutes_each=15)
    monkeypatch.setattr(review_store, "all_session_history", lambda: history)
    plan_store._store_day(TODAY, [
        {"id": "a", "text": "Finish all review", "kind": "task", "tags": [], "minutes": 30, "done": False,
         "doneAt": None, "ref": None, "start": None},
        {"id": "b", "text": "write essay", "kind": "task", "tags": [], "minutes": 45, "done": False,
         "doneAt": None, "ref": None, "start": None, "why": "You set it"}])
    assert plan_store.refresh_estimates(TODAY)
    items = {i["id"]: i for i in plan_store.load_day(TODAY)["items"]}
    assert items["a"]["minutes"] >= 45 and "3 reviews due" in items["a"]["why"] and items["a"]["link"] == "review"
    assert items["b"]["minutes"] == 45                    # a length you set is never touched
    assert not plan_store.refresh_estimates(TODAY)        # nothing new: no rewrite
