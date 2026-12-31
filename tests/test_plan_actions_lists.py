import board_store
import plan_actions
import quicknote_store


def test_notes_and_board_items_can_be_changed(tmp_path, monkeypatch):
    monkeypatch.setattr(quicknote_store, "PATH", str(tmp_path / "quicknote.json"))
    board = [{"id": "b", "name": "Essay", "importance": 5}]
    monkeypatch.setattr(board_store, "list_active_tasks", lambda: board)
    monkeypatch.setattr(board_store, "rename_task", lambda id_, name: board[0].update(name=name))
    quicknote_store.save(["get curtains", "bio"])
    plan_actions.execute([{"do": "edit_note", "text": "bio", "to": "bio poster due Fri"},
                          {"do": "rename_board", "name": "essay", "to": "AI essay"}])
    assert quicknote_store.load()[0] == ["get curtains", "bio poster due Fri"] and board[0]["name"] == "AI essay"
    assert plan_actions.execute([{"do": "remove_note", "text": "curtains"}]) == ["Kept the note get curtains"]
    plan_actions.execute([{"do": "remove_note", "text": "curtains"}], confirm=lambda q: True)
    assert quicknote_store.load()[0] == ["bio poster due Fri"]
