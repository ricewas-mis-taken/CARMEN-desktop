from PySide6.QtCore import Qt

from qt_ui import plan_tab


def test_the_chat_box_and_panel_grow(qtbot, isolate_review_db, isolate_state, isolate_config, monkeypatch, tmp_path):
    monkeypatch.setattr(plan_tab.plan_inbox, "plan_folder", lambda: str(tmp_path))
    tab = plan_tab.PlanTab()
    qtbot.addWidget(tab)
    tab.resize(1300, 800)
    tab.show()
    tab.ask.setChecked(True)
    short, narrow = tab.entry.height(), tab.chat.width()
    tab.entry.setText("a long message " * 20)
    qtbot.waitUntil(lambda: tab.entry.height() > short)
    for i in range(6):
        tab._say(f"message {i}")
    qtbot.waitUntil(lambda: tab.chat.width() > narrow)
    sent = []
    monkeypatch.setattr(tab, "_send", sent.append)
    qtbot.keyClick(tab.entry, Qt.Key_Return)
    assert len(sent) == 1 and tab.entry.text() == ""
    qtbot.waitUntil(lambda: tab.entry.height() == short)
