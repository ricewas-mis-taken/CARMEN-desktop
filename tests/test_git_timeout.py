"""A slow git is a failed command, not a crash report."""
import subprocess

import auto_updater


def test_a_git_timeout_is_a_failed_command(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 30)

    monkeypatch.setattr(auto_updater.subprocess, "run", timeout)
    result = auto_updater._run_git("fetch", "origin", "main")
    assert result.returncode == 1 and "timed out" in result.stderr
