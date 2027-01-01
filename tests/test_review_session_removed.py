"""A removed review record is hidden everywhere, and the removal is sent to the other computer."""
import calendar_store
import review_store
import sync_client


def test_a_removed_review_record_is_hidden_and_pushed(isolate_review_db):
    topic = review_store.create_topic("USACO")
    subject = review_store.create_subject(topic["id"], "Casework", "#123456")
    problem = review_store.create_problem(topic["id"], subject["id"], "Three Logos", 3, "link")
    review_store.finish_review_for_problem(problem["id"], 600, self_solved=False)
    conn = calendar_store._get_conn()
    conn.execute("UPDATE review_sessions SET is_deleted = 1")
    conn.commit()

    assert review_store.list_sessions(problem["id"]) == []
    assert review_store.all_session_history() == {}
    [sent] = sync_client._gather_review_sessions(conn, None)
    assert sent["is_deleted"] is True
