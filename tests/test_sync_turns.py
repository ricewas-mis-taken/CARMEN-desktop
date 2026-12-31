"""Sync passes take turns."""
import threading
import time

import sync_client


def test_sync_passes_take_turns(monkeypatch):
    running, overlaps = [], []

    def slow_pass():
        overlaps.append(len(running))
        running.append(1)
        time.sleep(0.05)
        running.pop()

    monkeypatch.setattr(sync_client, "_sync_now_locked", slow_pass)
    threads = [threading.Thread(target=sync_client.sync_now) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == [0, 0, 0, 0]
