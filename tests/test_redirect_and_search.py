"""A session the bot starts for a review times that problem; searching in Chrome shows Claude the page."""
import pytest

import hands
import plan_actions
import session_manager

pytestmark = pytest.mark.usefixtures("isolate_state")


def test_bot_started_review_is_tied_to_its_problem(isolate_review_db):
    import review_store
    topic = review_store.create_topic("USACO")
    subject = review_store.create_subject(topic["id"], "Graphs", "#5B8DEF")
    problem = review_store.create_problem(topic["id"], subject["id"], "Hoofball", stars=2, description_type="text")
    plan_actions.execute([{"do": "start_session", "minutes": 5, "title": "USACO review: Hoofball"}])
    assert session_manager.get_status()["reviewProblemId"] == problem["id"]


def test_search_web_opens_the_search_and_reads_chrome(monkeypatch):
    opened = []
    monkeypatch.setattr(plan_actions, "_open_site", opened.append)
    monkeypatch.setattr(hands, "allowed", lambda: True)
    told = hands.do({"do": "search_web", "query": "a b"}, lambda q: False, lambda f: f(), send=lambda job: {"said": "the page"})
    assert opened == ["https://www.google.com/search?q=a+b"] and "the page" in told
