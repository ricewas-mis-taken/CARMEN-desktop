"""An expired login is renewed before the live connection."""
import base64
import json
import time

import auth_manager
import sync_realtime


def _token(seconds_left):
    body = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + seconds_left}).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


def _fake_login(monkeypatch, first):
    held = {"token": first}
    monkeypatch.setattr(auth_manager, "get_access_token", lambda: held["token"])
    monkeypatch.setattr(auth_manager, "refresh_access_token", lambda: held.update(token="renewed") or True)


def test_expired_or_expiring_login_is_renewed(monkeypatch):
    for left in (-3600, 60):
        _fake_login(monkeypatch, _token(left))
        assert sync_realtime._current_token() == "renewed"


def test_a_fresh_or_unreadable_login_is_left_alone(monkeypatch):
    for token in (_token(3500), "not-a-jwt"):
        _fake_login(monkeypatch, token)
        assert sync_realtime._current_token() == token
