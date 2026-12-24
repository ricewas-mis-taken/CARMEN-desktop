"""Widget-level tests for the ported picker_gui dialogs
(qt_ui/picker_dialogs.py). The timer dialog test is the most important one
here: it protects the documented requirement that starting a session from
this dialog calls the exact same session_manager.start_session() the
Flask API's POST /session/start uses, so the desktop UI, tray, and browser
extension always agree on session state."""
import sys
from unittest.mock import MagicMock

import enforcer
import qt_ui.picker_dialogs as picker_dialogs
import session_manager


def test_timer_dialog_start_calls_start_session_with_expected_args(qtbot, isolate_state, monkeypatch):
    spy = MagicMock(wraps=session_manager.start_session)
    monkeypatch.setattr(session_manager, "start_session", spy)

    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)

    win._duration_edit.setText("42")
    win._hard_radio.setChecked(True)
    win._start()

    spy.assert_called_once()
    args = spy.call_args.args
    assert args[0] == 42.0
    assert args[1] == "hard"


def test_timer_dialog_rejects_invalid_duration(qtbot, isolate_state):
    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)

    win._duration_edit.setText("not a number")
    win._start()

    assert "valid duration" in win._status_label.text().lower()
    assert not session_manager.is_active()


def test_timer_dialog_rejects_zero_duration(qtbot, isolate_state):
    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)

    win._duration_edit.setText("0")
    win._start()

    assert not session_manager.is_active()


def test_timer_dialog_refuses_to_start_without_accessibility_trust_on_macos(
    qtbot, isolate_state, monkeypatch
):
    """macOS-only gate (see picker_dialogs._TimerDialog._start): hard/soft
    lock can't enforce anything without Accessibility permission, so the
    interactive Start Session button must refuse rather than start a session
    that silently can't do anything. enforcer.is_accessibility_trusted is
    only ever bound on the darwin branch (see enforcer.py's dispatch shim),
    so it's monkeypatched directly with raising=False rather than relying on
    a real darwin import here."""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(enforcer, "is_accessibility_trusted", lambda: False, raising=False)
    monkeypatch.setattr(picker_dialogs.QMessageBox, "exec", lambda self: None)
    monkeypatch.setattr(picker_dialogs.QMessageBox, "clickedButton", lambda self: None)
    spy = MagicMock(wraps=session_manager.start_session)
    monkeypatch.setattr(session_manager, "start_session", spy)

    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)
    win._duration_edit.setText("25")

    win._start()

    spy.assert_not_called()
    assert not session_manager.is_active()
    assert "accessibility" in win._status_label.text().lower()


def test_timer_dialog_starts_normally_when_accessibility_trusted_on_macos(
    qtbot, isolate_state, monkeypatch
):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(enforcer, "is_accessibility_trusted", lambda: True, raising=False)
    spy = MagicMock(wraps=session_manager.start_session)
    monkeypatch.setattr(session_manager, "start_session", spy)

    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)
    win._duration_edit.setText("25")

    win._start()

    spy.assert_called_once()


def test_blocklist_picker_not_active_saves_to_config(qtbot, isolate_state):
    import config

    win = picker_dialogs._BlocklistPicker()
    qtbot.addWidget(win)

    win._checklist.add_row("manualapp.exe", "manualapp.exe", checked=True)
    win._save()

    saved = config.load_config()
    assert "manualapp.exe" in saved["processBlocklist"]


def test_blocklist_picker_shows_and_saves_browser_profile_rows(qtbot, isolate_state, monkeypatch):
    """A currently-open Chrome/Edge profile window should be offered as its
    own checkbox, separate from the process-name rows, and checking it must
    save to browserProfileBlocklist (by AUMI) rather than processBlocklist
    (which would block the whole browser, every profile equally)."""
    import config

    monkeypatch.setattr(
        picker_dialogs.window_tracker,
        "list_known_browser_profiles",
        lambda: [
            {
                "process_name": "chrome.exe", "aumi": "Chrome", "label": "chrome.exe — Default",
                "is_running": True,
            },
            {
                "process_name": "chrome.exe", "aumi": "Chrome.UserData.Profile4",
                "label": "chrome.exe — Profile4", "is_running": False,
            },
        ],
    )

    win = picker_dialogs._BlocklistPicker()
    qtbot.addWidget(win)

    assert win._checklist.has_key("Chrome.UserData.Profile4")
    assert win._profile_aumi_keys == {"Chrome", "Chrome.UserData.Profile4"}

    win._checklist._checkboxes_by_key["chrome.userdata.profile4"][0].setChecked(True)
    win._save()

    saved = config.load_config()
    assert saved["browserProfileBlocklist"] == ["Chrome.UserData.Profile4"]
    assert "Chrome.UserData.Profile4" not in saved["processBlocklist"]


def test_timer_dialog_passes_saved_browser_profile_blocklist(qtbot, isolate_state, monkeypatch):
    import config

    config.update_config(lambda cfg: cfg.update({"browserProfileBlocklist": ["Chrome.UserData.Profile4"]}))

    spy = MagicMock(wraps=session_manager.start_session)
    monkeypatch.setattr(session_manager, "start_session", spy)

    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)
    win._duration_edit.setText("10")
    win._start()

    assert spy.call_args.kwargs["blocked_browser_profiles"] == ["Chrome.UserData.Profile4"]
    assert session_manager.get_status()["blockedBrowserProfiles"] == ["Chrome.UserData.Profile4"]


def test_manual_entry_requires_exe_suffix(qtbot, isolate_state, monkeypatch):
    monkeypatch.setattr("sys.platform", "win32")          # the .exe rule is Windows only
    win = picker_dialogs._BlocklistPicker()
    qtbot.addWidget(win)

    win._add_manual_entry("notanexe")
    assert "must end in .exe" in win._manual_status.text().lower()
    assert not win._checklist.has_key("notanexe")


def test_blocklist_picker_active_session_lists_current_blocklist_for_unblocking(qtbot, isolate_state):
    # Regression coverage: mid-session "Save" opens _ReasonDialog, which
    # previously raised NameError at construction time (QScrollArea was
    # used but not imported after the checklist unification edit) --
    # nothing in this test file exercised _ReasonDialog before, so that
    # bug shipped past every other test here undetected.
    session_manager.start_session(25, "soft", ["already.exe"], [])

    win = picker_dialogs._BlocklistPicker()
    qtbot.addWidget(win)
    # Mid-session, the picker lists what's currently blocked (not the full
    # installed-apps list) -- "already.exe" should already be a row.
    assert win._checklist.has_key("already.exe")
    win._checklist._checkboxes_by_key["already.exe"][0].setChecked(True)

    win._save()  # must not raise

    assert len(picker_dialogs._open_windows) >= 1
    reason_dialog = next(w for w in picker_dialogs._open_windows if isinstance(w, picker_dialogs._ReasonDialog))
    qtbot.addWidget(reason_dialog)
    assert "already.exe" in reason_dialog._reason_edits


def test_reason_dialog_confirm_requires_all_reasons(qtbot, isolate_state, monkeypatch):
    import enforcer
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    restore_calls = []
    monkeypatch.setattr(enforcer, "restore_window_for_process", lambda name: restore_calls.append(name))

    session_manager.start_session(25, "soft", ["a.exe", "b.exe"], [])
    win = picker_dialogs._ReasonDialog(["a.exe", "b.exe"])
    qtbot.addWidget(win)
    win.show()

    win._reason_edits["a.exe"].setText("needed")
    win._confirm()
    assert "b.exe" in win._status_label.text()
    assert win.isVisible()

    win._reason_edits["b.exe"].setText("also needed")
    win._confirm()
    status = session_manager.get_status()
    assert "a.exe" not in status["processBlocklist"]
    assert "b.exe" not in status["processBlocklist"]
    assert sorted(restore_calls) == ["a.exe", "b.exe"]


def test_edit_session_rules_dialog_prefills_current_session_state(qtbot, isolate_state):
    session_manager.start_session(25, "soft", ["a.exe"], ["good.com"])
    win = picker_dialogs._EditSessionRulesDialog()
    qtbot.addWidget(win)

    assert win._process_edit.toPlainText() == "a.exe"
    assert win._domain_edit.toPlainText() == "good.com"
    assert win._soft_radio.isChecked()


def test_edit_session_rules_dialog_saves_changes_to_the_live_session(qtbot, isolate_state):
    session_manager.start_session(25, "soft", ["a.exe"], ["good.com"])
    win = picker_dialogs._EditSessionRulesDialog()
    qtbot.addWidget(win)

    win._process_edit.setPlainText("b.exe, c.exe\nd.exe")
    win._domain_edit.setPlainText("other.com")
    win._hard_radio.setChecked(True)
    win._save()

    status = session_manager.get_status()
    assert status["processBlocklist"] == ["b.exe", "c.exe", "d.exe"]
    assert status["domainWhitelist"] == ["other.com"]
    assert status["lockMode"] == "hard"
    assert "updated" in win._status_label.text().lower()


def test_edit_session_rules_dialog_without_active_session_shows_message(qtbot, isolate_state):
    win = picker_dialogs._EditSessionRulesDialog()
    qtbot.addWidget(win)
    assert not hasattr(win, "_process_edit")


# ------------------------------------------------------------ rules picker ----

def _rules_picker(qtbot, monkeypatch, apps=(), profiles=()):
    import installed_apps
    import window_tracker
    monkeypatch.setattr(installed_apps, "list_installed_apps", lambda: [
        {"process_name": a, "display_name": a.replace(".exe", "").title()} for a in apps])
    monkeypatch.setattr(window_tracker, "list_known_browser_profiles", lambda: [
        {"aumi": p, "label": f"Chrome {p}", "is_running": True} for p in profiles])
    picker = picker_dialogs._BlocklistPicker(for_next_session=True)
    qtbot.addWidget(picker)
    return picker


def test_the_rules_picker_offers_apps_websites_and_browser_profiles(qtbot, isolate_state, monkeypatch):
    import config
    config.update_config(lambda cfg: cfg.update({"domainWhitelist": ["docs.google.com"]}))
    picker = _rules_picker(qtbot, monkeypatch, apps=["steam.exe"], profiles=["Chrome.Profile1"])
    assert picker._checklist.has_key("steam.exe")
    assert picker._checklist.has_key("Chrome.Profile1")
    assert picker._domains_checklist is not None and picker._domains_checklist.has_key("docs.google.com")


def test_the_rules_picker_works_while_a_session_runs(qtbot, isolate_state, monkeypatch):
    """The ordinary picker turns into "unblock what is blocked now" mid-session, listing nothing to add."""
    session_manager.start_session(25, "soft", ["discord.exe"], [])
    picker = _rules_picker(qtbot, monkeypatch, apps=["steam.exe"])
    assert not picker._session_active and picker._checklist.has_key("steam.exe")


def test_saving_the_rules_writes_all_three_lists(qtbot, isolate_state, monkeypatch):
    import config
    saved = []
    picker = _rules_picker(qtbot, monkeypatch, apps=["steam.exe", "discord.exe"], profiles=["Chrome.Profile1"])
    picker.on_saved = lambda: saved.append(True)
    picker._checklist._checkboxes_by_key["steam.exe"][0].setChecked(True)
    picker._checklist._checkboxes_by_key["chrome.profile1"][0].setChecked(True)
    picker._domain_edit.setText("https://Wikipedia.org/")
    picker._add_domain()
    picker._save()
    cfg = config.load_config()
    assert cfg["processBlocklist"] == ["steam.exe"]
    assert cfg["browserProfileBlocklist"] == ["Chrome.Profile1"]
    assert cfg["domainWhitelist"] == ["wikipedia.org"]
    assert saved == [True]
    assert "1 app(s), 1 browser profile(s) and 1 website(s)" in picker._status_label.text()


def test_a_blank_or_spaced_website_is_ignored(qtbot, isolate_state, monkeypatch):
    picker = _rules_picker(qtbot, monkeypatch)
    for bad in ("", "   ", "two words"):
        picker._domain_edit.setText(bad)
        picker._add_domain()
    assert picker._domains_checklist.checked_keys() == []


# ----------------------------------------------------------------- popup look ----

def test_every_popup_is_a_white_sheet_with_a_title(qtbot, isolate_state, isolate_review_db, tmp_path, monkeypatch):
    """The popups share one look: the PopupBg sheet and a title block at the top."""
    import board_store
    import tasks_store
    import qt_ui.board_tab as bt
    import qt_ui.nuclear_dialog as nd
    import qt_ui.review_tab as rt
    import qt_ui.task_editor as te
    monkeypatch.setattr(tasks_store, "TASKS_PATH", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(board_store, "BOARD_PATH", str(tmp_path / "board.json"))
    topic = rt.review_store.create_topic("T")
    subject = rt.review_store.create_subject(topic["id"], "S", "#4A90D9")
    problem = rt.review_store.create_problem(topic["id"], subject["id"], "P", stars=3, description_type="text",
                                             description_text="x")
    windows = [
        picker_dialogs._BlocklistPicker(for_next_session=True), picker_dialogs._TimerDialog(),
        picker_dialogs._EditSessionRulesDialog(), picker_dialogs._ReasonDialog(["a.exe"]),
        nd._NuclearReasonDialog(None, lambda s: ""), te._TaskEditor(None, on_saved=None),
        bt._AddTaskDialog(on_added=lambda t: None), rt._AddTopicDialog(on_added=lambda t: None),
        rt._DescriptionPopup(problem), rt._PostReviewDialog("P", on_submit=lambda *a: None),
        rt._RenameTopicDialog(topic["id"], "T", on_renamed=lambda *a: None), rt._ReviewStartDialog(problem, lambda p: None),
        rt._TopicTaskLinkDialog(topic, on_saved=lambda: None), rt._AddProblemDialog(topic["id"], on_added=lambda p: None),
    ]
    for window in windows:
        qtbot.addWidget(window)
        assert window.objectName() == "PopupBg", type(window).__name__
        roles = [label.property("role") for label in window.findChildren(picker_dialogs.QLabel)]
        assert "title" in roles, f"{type(window).__name__} has no title"


def test_the_primary_button_of_a_popup_is_marked_as_the_main_action(qtbot, isolate_state):
    win = picker_dialogs._TimerDialog()
    qtbot.addWidget(win)
    accents = [b.text() for b in win.findChildren(picker_dialogs.QPushButton) if b.property("class") == "AccentButton"]
    assert accents == ["Start session"]
