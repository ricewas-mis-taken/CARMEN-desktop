"""The app must start on a computer that already has data: module-level loading only runs when files exist."""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_session_manager_imports_with_a_saved_session(tmp_path):
    state = {"isActive": True, "isPaused": True, "lockMode": "hard", "startTime": "2026-12-26T11:31:28",
             "endTime": "2026-12-26T19:45:56", "frozenSecondsRemaining": 600, "processBlocklist": ["a.exe"],
             "parkedSessions": []}
    (tmp_path / "session_state.json").write_text(json.dumps(state), encoding="utf-8")
    result = subprocess.run([sys.executable, "-c", "import session_manager"], cwd=ROOT, capture_output=True,
                            text=True, timeout=60, env=dict(os.environ, CARMEN_PRIVATE_DIR=str(tmp_path)))
    assert result.returncode == 0, result.stderr
