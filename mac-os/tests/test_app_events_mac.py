import importlib

import session_manager


def _events(mac_world, monkeypatch, blocked=("Discord",)):
    mod = importlib.import_module("mac_os.app_events_mac")
    acted = []
    monkeypatch.setattr(mod.enforcer_mac, "_process_name_for", lambda pid: {1: "Discord", 2: "TextEdit"}[pid])
    monkeypatch.setattr(mod.enforcer_mac, "is_blocked_window", lambda name, pid: name in blocked)
    monkeypatch.setattr(mod.enforcer_mac, "hard_lock_redirect", lambda name: acted.append(("redirect", name)))
    monkeypatch.setattr(mod.enforcer_mac, "rehide_blocked", lambda name, pid: acted.append(("hide", name)))
    monkeypatch.setattr(mod.enforcer, "record_violation_deduped", lambda name: acted.append(("violation", name)))
    monkeypatch.setattr(session_manager, "in_enforcement_grace", lambda: False)
    return mod, acted


def test_a_blocked_app_is_dealt_with_as_it_opens(mac_world, monkeypatch, isolate_state):
    mod, acted = _events(mac_world, monkeypatch)
    session_manager.start_session(25, "hard", ["Discord"], [])
    assert mod.enforce(1) is True
    assert acted == [("violation", "Discord"), ("redirect", "Discord"), ("hide", "Discord")]


def test_allowed_apps_soft_lock_and_no_session_are_left_alone(mac_world, monkeypatch, isolate_state):
    mod, acted = _events(mac_world, monkeypatch)
    assert mod.enforce(1) is False
    session_manager.start_session(25, "soft", ["Discord"], [])
    assert mod.enforce(1) is False
    session_manager.start_session(25, "hard", ["Discord"], [])
    assert mod.enforce(2) is False
    session_manager.pause_session()
    assert mod.enforce(1) is False
    assert acted == []


def test_apps_already_open_at_the_start_are_tidied_without_a_violation(mac_world, monkeypatch, isolate_state):
    mod, acted = _events(mac_world, monkeypatch)
    session_manager.start_session(25, "hard", ["Discord"], [])
    monkeypatch.setattr(session_manager, "in_enforcement_grace", lambda: True)
    assert mod.enforce(1) is True
    assert acted == [("hide", "Discord")]
